// PaisaSense page helpers. Everything here is optional: every page works without JavaScript.

(function () {
  "use strict";

  // 1. Stop a form being sent twice by a double tap (which would save a spend twice).
  document.addEventListener("submit", function (event) {
    if (event.defaultPrevented) return;            // e.g. the user said No to a confirm box
    var form = event.target;
    if (form.dataset.sent === "1") { event.preventDefault(); return; }
    form.dataset.sent = "1";
    setTimeout(function () { form.dataset.sent = ""; }, 4000);
  });

  // 2. Unread count on the bell, and device notifications while the app is open.
  //    Browsers only allow these after the user says yes (see Settings > Device notifications).
  var badge = document.getElementById("unread-count");
  var stored = localStorage.getItem("ps-last-note");
  var lastSeen = stored === null ? null : Number(stored);   // null = first visit on this browser

  function showDevice(item) {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    try {
      var n = new Notification(item.title, { body: item.body, tag: "ps-" + item.id });
      n.onclick = function () { window.focus(); window.location.href = "/notifications"; };
    } catch (e) { /* some phones only allow notifications from a service worker */ }
  }

  function poll() {
    fetch("/api/me/notifications?after=" + (lastSeen || 0), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        if (badge) {
          badge.textContent = data.unread > 9 ? "9+" : String(data.unread);
          badge.hidden = data.unread === 0;
        }
        var newest = lastSeen || 0;
        data.items.forEach(function (item) {
          if (lastSeen !== null) showDevice(item);   // first visit: no flood of old alerts
          newest = Math.max(newest, item.id);
        });
        lastSeen = newest;
        localStorage.setItem("ps-last-note", String(lastSeen));
      })
      .catch(function () {});
  }
  poll();
  setInterval(poll, 60000);

  // File pickers that send themselves as soon as a file is chosen (bill upload, vault).
  document.querySelectorAll("input[data-autosubmit]").forEach(function (input) {
    input.addEventListener("change", function () {
      if (!input.files.length) return;
      var note = document.querySelector("[data-uploading]");
      if (note) note.hidden = false;
      input.form.requestSubmit ? input.form.requestSubmit() : input.form.submit();
    });
  });

  // Print buttons (household report).
  document.querySelectorAll("[data-print]").forEach(function (b) {
    b.addEventListener("click", function () { window.print(); });
  });

  // 3. "Turn on device notifications" button (Settings page).
  var askButton = document.getElementById("ask-notifications");
  if (askButton) {
    var status = document.getElementById("notification-status");
    function describe() {
      if (!("Notification" in window)) { status.textContent = "This browser cannot show notifications."; askButton.hidden = true; return; }
      status.textContent = Notification.permission === "granted" ? "On for this browser."
        : Notification.permission === "denied" ? "Blocked. Allow notifications for this site in your browser settings." : "Off for this browser.";
      askButton.hidden = Notification.permission !== "default";
    }
    askButton.addEventListener("click", function () { Notification.requestPermission().then(describe); });
    describe();
  }
})();
