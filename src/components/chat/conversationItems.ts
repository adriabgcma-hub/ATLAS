import type { ChatMessage, ToolResultEvent } from '../../types/contracts'

export type ConversationItem =
  | { kind: 'message'; message: ChatMessage; index: number }
  | { kind: 'tool'; card: ToolResultEvent; key: string }

/** Tarjetas del turno antes de su respuesta; las de un turno sin respuesta
 *  quedan al final. Así el orden cuenta qué hizo Atlas y qué dijo después. */
export function buildConversationItems(
  messages: ChatMessage[],
  toolCards: ToolResultEvent[],
): ConversationItem[] {
  const cardsByRequest = new Map<string, ToolResultEvent[]>()
  for (const card of toolCards) {
    const list = cardsByRequest.get(card.requestId)
    if (list) list.push(card)
    else cardsByRequest.set(card.requestId, [card])
  }
  const renderedCards = new Map<string, number>()
  const items: ConversationItem[] = []
  const pushCards = (requestId: string, from: number) => {
    const cards = cardsByRequest.get(requestId) ?? []
    for (let i = from; i < cards.length; i += 1) {
      items.push({
        kind: 'tool',
        card: cards[i],
        key: `${requestId}:${cards[i].toolId}:${cards[i].timestamp}:${i}`,
      })
    }
  }
  messages.forEach((message, index) => {
    if (message.role === 'assistant' && !renderedCards.has(message.requestId)) {
      pushCards(message.requestId, 0)
      renderedCards.set(message.requestId, cardsByRequest.get(message.requestId)?.length ?? 0)
    }
    items.push({ kind: 'message', message, index })
  })
  // Solo las tarjetas del turno vivo (último request) quedan al final mientras
  // la respuesta no llega; las de turnos anteriores sin respuesta son restos y
  // no deben reaparecer debajo.
  const lastRequestId = messages.length > 0 ? messages[messages.length - 1].requestId : ''
  for (const [requestId, cards] of cardsByRequest) {
    if (requestId !== lastRequestId) continue
    const from = renderedCards.get(requestId) ?? 0
    if (from < cards.length) pushCards(requestId, from)
  }
  return items
}
