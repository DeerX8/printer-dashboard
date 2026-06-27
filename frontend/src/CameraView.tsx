import { useEffect, useRef } from 'react'

// Loads go2rtc's <video-stream> web component once. It negotiates WebRTC first
// (lowest latency) and falls back to MSE/MJPEG automatically. Served by go2rtc
// under the proxied /go2rtc base path.
let loader: Promise<void> | null = null
function loadPlayer(): Promise<void> {
  if (!loader) {
    loader = new Promise<void>((resolve, reject) => {
      if (customElements.get('video-stream')) return resolve()
      const s = document.createElement('script')
      s.type = 'module'
      s.src = '/go2rtc/video-stream.js'
      s.onload = () => resolve()
      s.onerror = () => reject(new Error('camera player failed to load'))
      document.head.appendChild(s)
    })
  }
  return loader
}

export function CameraView({ stream }: { stream: string }) {
  const host = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let cancelled = false
    const mount = host.current

    // The player injects its <video> asynchronously — mute it as soon as it
    // appears (defense in depth alongside media:'video' below).
    const observer = mount
      ? new MutationObserver(() => {
          mount.querySelectorAll('video').forEach((v) => {
            v.muted = true
          })
        })
      : null
    observer?.observe(mount as Node, { childList: true, subtree: true })

    loadPlayer()
      .then(() => {
        if (cancelled || !mount) return
        const el = document.createElement('video-stream') as HTMLElement & {
          mode: string
          media: string
          background: boolean
          src: URL | string
        }
        // WebRTC (low latency) first, then MSE, then MJPEG for camera sources
        // go2rtc serves without H264.
        el.mode = 'webrtc,mse,mjpeg'
        // Video only — never negotiate an audio track, so monitoring cameras
        // are silent by default.
        el.media = 'video'
        el.background = false
        el.setAttribute('style', 'width:100%;height:100%')
        el.src = new URL(`/go2rtc/api/ws?src=${encodeURIComponent(stream)}`, location.href)
        mount.replaceChildren(el)
      })
      .catch(() => {
        // Fallback: plain MJPEG <img> through the proxy (works everywhere, no audio).
        if (cancelled || !mount) return
        const img = document.createElement('img')
        img.src = `/go2rtc/api/stream.mjpeg?src=${encodeURIComponent(stream)}`
        img.alt = 'Live camera'
        img.setAttribute('style', 'width:100%;height:100%;object-fit:cover')
        mount.replaceChildren(img)
      })

    return () => {
      cancelled = true
      observer?.disconnect()
      mount?.replaceChildren()
    }
  }, [stream])

  return <div className="cam__video" ref={host} role="img" aria-label="Live camera feed" />
}
