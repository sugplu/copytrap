/* Shared teacher app bar. Put <div id="appbar" data-active="quizzes"></div> at the top of a page. */
(function () {
  var host = document.getElementById("appbar");
  if (!host) return;
  var active = host.getAttribute("data-active") || "";
  var links = [
    ["quizzes", "/", "My Quizzes"],
    ["create", "builder.html", "Create"],
    ["canvas", "canvas.html", "Canvas"],
    ["help", "demo.html", "How it works"]
  ];
  var nav = links.map(function (l) {
    return '<a href="' + l[1] + '"' + (l[0] === active ? ' class="on" aria-current="page"' : "") + ">" + l[2] + "</a>";
  }).join("");
  host.className = "appbar";
  host.innerHTML =
    '<a class="appbar-brand" href="/" aria-label="CopyTrap home">' +
      '<span class="appbar-logo" aria-hidden="true">' +
        '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
          '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>' +
      "</span>CopyTrap</a>" +
    '<nav class="appbar-nav" aria-label="Main">' + nav + "</nav>" +
    '<span class="appbar-right" id="appbarRight"></span>';
  fetch("/api/classroom", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (c) {
    if (!c.cloud) return;
    var b = document.createElement("button");
    b.type = "button";
    b.className = "appbar-signout";
    b.textContent = "Sign out";
    b.onclick = function () {
      fetch("/api/auth/logout", { method: "POST" }).finally(function () { location.href = "/login.html"; });
    };
    document.getElementById("appbarRight").append(b);
  }).catch(function () {});
})();
