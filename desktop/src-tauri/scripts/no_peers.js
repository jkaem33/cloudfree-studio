// Offline and Enterprise, every frame, before any script of the page: peer connections and WebTransport do not go
// through a proxy, so they are taken away. The same list as in mac-app/Sources/WebWindowController.swift.
(function () {
  'use strict';
  ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel', 'WebTransport'].forEach(function (name) {
    try { delete window[name]; } catch (e) { /* not configurable: overwritten below */ }
    if (name in window) {
      try { Object.defineProperty(window, name, { value: undefined }); } catch (e) { window[name] = undefined; }
    }
  });
})();
