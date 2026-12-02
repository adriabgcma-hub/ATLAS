# Consolas de prueba de Hefesto

Herramientas manuales para hablar con el listener mTLS de Hefesto
(`https://atlas-hub.local:8767`) sin pasar por la app. El código se versiona
aquí; las credenciales **no**.

## Credenciales

Los dos scripts leen los certificados de `$HEFESTO_HOME`:

- Por defecto: `~/Library/Application Support/atlas-hefesto-test/`
- Contenido: `ca.pem`, `device.pem`/`device.key`,
  `controller.pem`/`controller.key`, `server.pem`/`server.key` y `peers.json`
  (huellas SHA-256 de `device` y `controller`).
- Permisos: directorio `700`, claves `600`.

Los certificados vigentes se regeneraron el 2026-12-02; el servidor incluye
`atlas-hub.local`, `atlas-hub` y el nombre MagicDNS
`atlas-hub.tail971f40.ts.net`. Son los que `atlas-hub` tiene registrados. Si se
pierden hay que regenerarlos **y** actualizar el relay.

## Uso

```bash
./hefesto-echo "hola"        # registra el dispositivo, pide eco y devuelve el texto
./hefesto-echo --status      # estado del dispositivo (generación, lease, suspensión)
./hefesto-control status     # estado visto desde el certificado controller
./hefesto-control resume|abort
./hefesto-control submit "texto"
```

Variables:

- `HEFESTO_HOME`: directorio de credenciales.
- `HEFESTO_URL`: por defecto `https://atlas-hub.local:8767`. Los scripts
  resuelven IPv4 porque mDNS anuncia primero un IPv6 link-local donde el relay
  no escucha, pero conservan el nombre para SNI y verificación. Desde fuera de
  casa, apunta a `https://atlas-hub.tail971f40.ts.net:8767` con Tailscale
  activo.

## Regenerar credenciales

```bash
./generate-certs.sh           # crea CA + device/controller/server en $HEFESTO_HOME
./generate-certs.sh --force   # sobrescribe (invalida lo que atlas-hub confía)
```

Después hay que desplegar en `atlas-hub` los nuevos `ca.pem`, `server.pem`,
`server.key` y `peers.json` y reiniciar `atlas-relay` (requiere la contraseña de
`adria_admin`; el sudoers sin contraseña solo cubre el deploy del relay):

```bash
scp ca.pem server.pem server.key peers.json adria_admin@atlas-hub:/tmp/hefesto-new/
ssh -t adria_admin@atlas-hub 'sudo install -d -m 700 -o atlas -g atlas /opt/atlas/hefesto \
  && sudo install -m 600 -o atlas -g atlas /tmp/hefesto-new/server.key /opt/atlas/hefesto/ \
  && sudo install -m 644 -o atlas -g atlas /tmp/hefesto-new/{ca.pem,server.pem,peers.json} /opt/atlas/hefesto/ \
  && rm -rf /tmp/hefesto-new && sudo systemctl restart atlas-relay'
```

El relay los lee de `HEFESTO_TLS_CA`, `HEFESTO_TLS_CERT`, `HEFESTO_TLS_KEY` y
`HEFESTO_PEERS_FILE` (en `/opt/atlas/hefesto`). Los pasos completos están en
`docs/hefesto-plan.md` §8. La app usa los suyos, copiados en
`~/Library/Application Support/com.atlas.next/hefesto/` (`ca.pem`, `device.pem`,
`device-key.pem`); hay que actualizarlos a la vez o dejará de conectar.
