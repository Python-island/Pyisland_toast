// 连接 Python 端注册的 toastBridge。
// 普通浏览器预览时没有 QWebChannel，返回 null，由页面进入 mock 模式。
export function connectBridge(objectName = 'toastBridge') {
  return new Promise((resolve) => {
    if (
      typeof QWebChannel === 'undefined' ||
      typeof window.qt === 'undefined' ||
      !window.qt.webChannelTransport
    ) {
      console.warn('[toast] QWebChannel 不可用，使用浏览器预览模式。')
      resolve(null)
      return
    }

    new QWebChannel(window.qt.webChannelTransport, (channel) => {
      const bridge = channel.objects[objectName]
      if (!bridge) {
        console.warn(`[toast] QWebChannel 中找不到 ${objectName}`)
      }
      resolve(bridge || null)
    })
  })
}
