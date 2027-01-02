import type { AdminOrder } from '../../api/adminOrders'

export function confirmResetDelivery(order: AdminOrder) {
  return window.confirm([
    order.status === 'EXPIRED'
      ? `Restore access to order #${order.id}?`
      : `Create a new download link for order #${order.id}?`,
    'The old link will stop working, the download count will return to zero and access will last 30 days.',
    order.refunded_pence > 0
      ? 'This order has a refund recorded. The customer will regain access but will not be emailed.'
      : 'If email is switched on, the customer will be sent the new link.',
  ].join('\n\n'))
}

export function confirmRelease(order: AdminOrder) {
  return window.confirm([
    `Send order #${order.id} to the customer now?`,
    'They can download every photo that has been uploaded. Any full-size photo that is still missing will not open, '
      + 'and this order will stop waiting for it.',
    'If email is switched on, the customer will be told their photos are ready.',
  ].join('\n\n'))
}

export function confirmExpireDelivery(order: AdminOrder) {
  return window.confirm(
    `Expire order #${order.id}?\n\nThe customer will lose access to their photos until you reset delivery.`,
  )
}
