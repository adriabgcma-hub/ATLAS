import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ConversationPanel } from './ConversationPanel'
import { buildConversationItems } from './conversationItems'
import type { ChatMessage, ToolResultEvent } from '../../types/contracts'

function msg(partial: Partial<ChatMessage>): ChatMessage {
  return {
    requestId: 'req-1',
    sessionId: 'ses-1',
    role: 'assistant',
    content: 'eco',
    source: 'local',
    timestamp: '2026-10-29T00:00:00.000Z',
    ...partial,
  }
}

function tool(partial: Partial<ToolResultEvent>): ToolResultEvent {
  return {
    type: 'tool.result',
    requestId: 'req-1',
    sessionId: 'ses-1',
    timestamp: '2026-10-29T00:00:01.000Z',
    toolId: 'calendar_write',
    summary: 'Crear evento en Deberes',
    status: 'succeeded',
    ...partial,
  }
}

describe('etiquetas de la conversación', () => {
  it('marca HEFESTO el mensaje continuador', () => {
    const html = renderToStaticMarkup(
      <ConversationPanel
        messages={[msg({ agent: 'hefesto', taskId: 'tsk-1' })]}
        toolCards={[]}
      />,
    )
    expect(html).toContain('HEFESTO')
    expect(html).toContain('chat-msg-hefesto')
  })

  it('mantiene ATLAS para el resto de mensajes assistant', () => {
    const html = renderToStaticMarkup(
      <ConversationPanel
        messages={[msg({}), msg({ requestId: 'req-2' })]}
        toolCards={[]}
      />,
    )
    expect(html).toContain('ATLAS')
    expect(html).not.toContain('HEFESTO')
  })
})

describe('tarjetas de herramientas', () => {
  it('muestra el resumen y el estado de la herramienta', () => {
    const html = renderToStaticMarkup(
      <ConversationPanel
        messages={[msg({})]}
        toolCards={[tool({ status: 'failed', summary: 'Crear evento en Deberes' })]}
      />,
    )
    expect(html).toContain('chat-tool')
    expect(html).toContain('Crear evento en Deberes')
    expect(html).toContain('Falló')
  })

  it('coloca la tarjeta antes de la respuesta del turno', () => {
    const items = buildConversationItems(
      [msg({ content: 'Evento creado' })],
      [tool({})],
    )
    expect(items.map((item) => item.kind)).toEqual(['tool', 'message'])
  })

  it('deja al final las tarjetas del turno vivo sin respuesta', () => {
    const items = buildConversationItems(
      [msg({ requestId: 'req-1', role: 'user', content: 'abre algo' })],
      [tool({ requestId: 'req-1' })],
    )
    expect(items.map((item) => item.kind)).toEqual(['message', 'tool'])
  })

  it('ignora las tarjetas de turnos anteriores sin respuesta', () => {
    const items = buildConversationItems(
      [msg({ requestId: 'req-2', content: 'Otra respuesta' })],
      [tool({ requestId: 'req-1' })],
    )
    expect(items.map((item) => item.kind)).toEqual(['message'])
  })

  it('usa la identidad de Hefesto para sus herramientas', () => {
    const html = renderToStaticMarkup(
      <ConversationPanel
        messages={[msg({})]}
        toolCards={[tool({ toolId: 'hefesto_media', summary: 'Subir el volumen' })]}
      />,
    )
    expect(html).toContain('HEFESTO')
    expect(html).toContain('chat-tool-hefesto')
  })
})
