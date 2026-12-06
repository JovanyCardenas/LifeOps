{% load static %}{% url 'mobile_offline' as offline %}{% url 'reminder_inbox' as reminders %}{% static 'core/img/lifeops-mark-v2-192.png' as app_icon %}
const cachePrefix = "lifeops-offline-";
const cacheName = cachePrefix + "v2";
const offlineURL = new URL("{{ offline|escapejs }}", self.location.origin).href;
const iconURL = new URL("{{ app_icon|escapejs }}", self.location.origin).href;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(cacheName)
    .then((cache) => cache.addAll([
      new Request(offlineURL, { credentials: "omit", cache: "reload" }),
      new Request(iconURL, { credentials: "omit", cache: "reload" }),
    ]))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((key) => key.startsWith(cachePrefix) && key !== cacheName).map((key) => caches.delete(key))
  )).then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || new URL(request.url).origin !== self.location.origin) return;
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(async () => {
      const cache = await caches.open(cacheName);
      return (await cache.match(offlineURL)) || Response.error();
    }));
  } else if (request.url === iconURL) {
    event.respondWith(caches.open(cacheName).then(async (cache) => (await cache.match(iconURL)) || fetch(request)));
  }
});

self.addEventListener("push", (event) => {
  event.waitUntil(self.registration.showNotification("LifeOps reminders", {
    body: "Open LifeOps to review your reminders.", tag: "lifeops-reminders", icon: iconURL,
  }));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(self.clients.openWindow("{{ reminders|escapejs }}"));
});
