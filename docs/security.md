# Seguridad y privacidad

## Reglas principales

- No guardar claves API, tokens, contraseñas, cookies ni claves privadas en el repositorio.
- Mantener los secretos en el llavero del sistema o en archivos locales ignorados por Git.
- No exponer secretos, rutas privadas ni datos personales en logs, prompts o mensajes de interfaz.
- Aplicar el principio de mínimo privilegio a cada herramienta, integración y sesión.
- Mantener desactivadas las capacidades no solicitadas por el usuario.

## Permisos y confirmaciones

Las herramientas declaran su nivel de riesgo. **Solo** `hefesto_terminal` y las
operaciones de archivo (`list_dir`, `read_file`, `write_file`, `rename`) requieren
confirmación explícita. Calendario, captura de pantalla, teclado, multimedia,
ventanas, apps, sistema y abrir web se ejecutan sin permiso (decisión del usuario,
2026-12-02) y dejan tarjeta de resultado cuando procede. Las escrituras siguen
limitadas a las raíces autorizadas, el terminal a su lista blanca y el calendario
a `CALDAV_EDIT_CALENDARS`; ninguna confirmación levanta esas listas.

Una cadena de 2+ pasos de terminal o archivos se aprueba una vez con
`atlas_plan`. El plan guarda la huella canónica de cada paso y solo autoriza
coincidencias exactas; una desviación vuelve a pedir confirmación individual.

La ausencia de respuesta nunca equivale a autorización. Las confirmaciones deben
caducar, estar vinculadas a una única petición y poder rechazarse o cancelarse.

Para Hefesto rige la matriz de [su plan](./hefesto-plan.md): prohibición >
autorización individual > plan > adaptador trivial. Crear no permite sobrescribir
y no se admite elevación mediante `sudo`. Las excepciones triviales están
limitadas a las herramientas definidas en el plan.

## Frontera de Hefesto (dispositivo en la app; listener de prueba activo en atlas-hub)

El HTTP de Atlas no autoriza acciones del Mac. Hefesto usa un listener distinto con
mTLS, CA explícita y registro de huellas de certificados ligado a rol/dispositivo.
La huella se comprueba al terminar el handshake, antes de procesar HTTP, y un
certificado no listado se cierra sin respuesta; cada conexión tiene un plazo
absoluto que la cierra aunque el cliente gotee bytes, para que el trabajo lento
previo a la autenticación no agote las plazas del listener.
No hay activación por defecto, downgrade ni credenciales en frontend. Los mensajes
de chat solo proponen herramientas; la ejecución real vive en la app y pasa por
la matriz de permisos. Las entradas y confirmaciones de delegación real están
implementadas.

El ejecutor solo acepta encargos con el dispositivo activo: al arrancar se activa
solo si no hay una suspensión pendiente; suspender (app, Hub Panel o control remoto)
deja un marcador `hefesto-suspended` en el directorio de datos de la app que exige
reactivación manual, también tras reiniciar. Las instancias, generaciones, leases e
invocaciones impiden reutilizar entregas antiguas. Un resultado desconocido no se
reejecuta. El aborto local no depende de la red y no revierte efectos ya producidos.
Desde 2026-10-28 el bucle nativo vive dentro de la app Tauri (un solo hilo, ligado a
su vida): lee las credenciales mTLS del entorno del proceso o del directorio
privado de datos de la app, el webview nunca las ve y no ejecuta nada hasta que la
app activa el dispositivo (sola al arrancar o a mano tras suspender). Sin
credenciales no hay hilo ni indicador. El atajo, el
control desde Hub Panel y la matriz de fallos están verificados.

Las pruebas usan certificados efímeros y texto ficticio. No provisionar certificados,
TCC ni secretos reales sin permiso. El journal de eco persiste texto de prueba para
validar duplicados; no admite documentos privados ni hace llamadas a proveedores.
Desde 2026-10-28 el listener está activo en atlas-hub (8767, LAN y tailnet según
la configuración de red) con una PKI
de prueba fuera del repo; la app en dev se conecta con ella y se activa desde el
indicador, sin enlace con Telegram. Sus credenciales y el journal contienen
únicamente material de prueba.
La operación `outcome` exige rol controller y es lectura pura: no muta estado.

## Datos

Atlas debe distinguir entre:

- **Públicos**: pueden mostrarse o enviarse según la configuración.
- **Locales**: permanecen en el dispositivo.
- **Sensibles**: requieren minimización y consentimiento.
- **Secretos**: nunca se incluyen en prompts, logs ni eventos de interfaz.

Los datos enviados a proveedores externos deben estar limitados al contexto necesario y reflejarse en la configuración de privacidad.

## Audio y sensores

El micrófono, la escucha permanente, el wake word, STT y TTS deben permanecer desactivados hasta que el usuario los active expresamente. La interfaz debe mostrar cuándo un sensor está en uso y ofrecer una forma inmediata de detenerlo.

## Auditoría

Las operaciones deben poder relacionarse mediante `requestId` y `sessionId`. La auditoría puede registrar estados, herramientas y resultados generales, pero debe redactar tokens, cabeceras de autorización, cookies, rutas sensibles y contenido privado innecesario.

