/* Salon Lumière : la page avance de 9h à 19h au fil du défilement. */
(function () {
  "use strict";
  var root = document.documentElement;
  var still = window.matchMedia("(prefers-reduced-motion: reduce)");
  var $$ = function (s) { return Array.prototype.slice.call(document.querySelectorAll(s)); };

  // Un ciel par heure : [heure, clarté, chroma, teinte] en OKLCH.
  var SKY = [
    [9, 0.38, 0.07, 215],
    [12, 0.40, 0.14, 262],
    [15, 0.42, 0.105, 48],
    [17, 0.36, 0.115, 18],
    [19, 0.23, 0.075, 325]
  ];

  function skyAt(hour) {
    var i = 0;
    while (i < SKY.length - 2 && hour > SKY[i + 1][0]) i++;
    var a = SKY[i], b = SKY[i + 1];
    var k = Math.min(1, Math.max(0, (hour - a[0]) / (b[0] - a[0])));
    var turn = ((b[3] - a[3] + 540) % 360) - 180; // chemin de teinte le plus court
    return "oklch(" + (a[1] + (b[1] - a[1]) * k).toFixed(3) + " " +
      (a[2] + (b[2] - a[2]) * k).toFixed(3) + " " + ((a[3] + turn * k + 360) % 360).toFixed(1) + ")";
  }

  var sections = $$("section[data-hour]");
  var header = document.querySelector(".top");
  var clock = document.querySelector(".clock-time");
  var themeColor = document.querySelector('meta[name="theme-color"]');
  var atelier = document.querySelector(".atelier-window");
  var heroImage = document.querySelector(".hero-photo img");

  function currentHour() {
    var middle = window.scrollY + window.innerHeight / 2;
    var points = sections.map(function (s, i) {
      var max = document.documentElement.scrollHeight - window.innerHeight;
      var center = s.offsetTop + s.offsetHeight / 2;
      // La première et la dernière heure sont atteintes aux extrémités de la page.
      if (i === 0) center = window.innerHeight / 2;
      if (i === sections.length - 1) center = Math.min(center, max + window.innerHeight / 2);
      return [center, Number(s.dataset.hour)];
    });
    for (var i = 0; i < points.length - 1; i++) {
      var a = points[i], b = points[i + 1];
      if (middle <= b[0]) return a[1] + (b[1] - a[1]) * Math.max(0, (middle - a[0]) / (b[0] - a[0]));
    }
    return points[points.length - 1][1];
  }

  var queued = false;
  function paint() {
    queued = false;
    var hour = currentHour();
    var sky = skyAt(hour);
    root.style.setProperty("--sky", sky);
    root.style.setProperty("--t", ((hour - 9) / 10).toFixed(4));
    themeColor.content = sky;
    var quarter = Math.round(hour * 4) / 4;
    clock.textContent = String(Math.floor(quarter)).padStart(2, "0") + ":" +
      String((quarter % 1) * 60).padStart(2, "0");
    header.classList.toggle("scrolled", window.scrollY > 24);

    if (still.matches) return;
    var box = atelier.getBoundingClientRect();
    var open = Math.min(1, Math.max(0, (window.innerHeight - box.top) / (window.innerHeight * 0.95)));
    atelier.style.setProperty("--open", open.toFixed(3));
    if (window.scrollY < window.innerHeight * 1.2) {
      heroImage.style.setProperty("--shift", (-window.scrollY * 0.09).toFixed(1) + "px");
    }
  }
  function schedule() {
    if (!queued) { queued = true; window.requestAnimationFrame(paint); }
  }
  window.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", schedule);
  paint();

  // Apparitions : le contenu est visible par défaut, l'animation se joue à son arrivée.
  function whenSeen(elements, threshold, action) {
    if (!("IntersectionObserver" in window)) return elements.forEach(action);
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) { action(entry.target); observer.unobserve(entry.target); }
      });
    }, { threshold: threshold });
    elements.forEach(function (el) { observer.observe(el); });
  }
  whenSeen($$(".reveal, .reveal-photo").filter(function (el) {
    return el.getBoundingClientRect().top > window.innerHeight;
  }), 0.2, function (el) { el.classList.add("in"); });
  whenSeen($$(".demo"), 0.45, function (el) { el.classList.add("play"); });

  // Prestations : la photo suit la ligne survolée, active au clavier, ou au centre de l'écran.
  var rows = $$(".service-list li");
  var shots = $$(".service-stage img");
  function activate(name) {
    rows.forEach(function (r) { r.classList.toggle("active", r.dataset.service === name); });
    shots.forEach(function (s) { s.classList.toggle("active", s.dataset.for === name); });
  }
  rows.forEach(function (row) {
    row.addEventListener("pointerenter", function () { activate(row.dataset.service); });
    row.addEventListener("focusin", function () { activate(row.dataset.service); });
  });
  if ("IntersectionObserver" in window) {
    var centered = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) activate(e.target.dataset.service); });
    }, { rootMargin: "-48% 0px -48% 0px" });
    rows.forEach(function (r) { centered.observe(r); });
  }

  // Boutons « réserver » : ouvrent RendezIA, avec un début de phrase le cas échéant.
  $$("[data-book]").forEach(function (button) {
    button.addEventListener("click", function () {
      if (window.RendezIA) window.RendezIA.open(button.getAttribute("data-book"));
    });
  });

  // Les boutons principaux se laissent attirer par le pointeur.
  if (window.matchMedia("(pointer: fine)").matches && !still.matches) {
    $$(".btn-big").forEach(function (button) {
      button.addEventListener("pointermove", function (e) {
        var r = button.getBoundingClientRect();
        button.style.translate = ((e.clientX - r.left - r.width / 2) * 0.18).toFixed(1) + "px " +
          ((e.clientY - r.top - r.height / 2) * 0.3).toFixed(1) + "px";
      });
      button.addEventListener("pointerleave", function () { button.style.translate = ""; });
    });
  }

  // Ouvert ou fermé, à l'heure du salon (Paris), quel que soit le fuseau du visiteur.
  var parts = {};
  new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Paris", weekday: "short", hour: "2-digit", hourCycle: "h23"
  }).formatToParts(new Date()).forEach(function (p) { parts[p.type] = p.value; });
  var day = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(parts.weekday);
  var hourNow = Number(parts.hour);
  var row = document.querySelector('tr[data-day="' + day + '"]');
  if (row) row.classList.add("today");
  var status = "Fermé le dimanche. Réservez pour la semaine.";
  if (day !== 0) {
    status = hourNow >= 9 && hourNow < 19 ? "Ouvert en ce moment, jusqu'à 19h."
      : "Fermé pour le moment. La réservation reste ouverte.";
  }
  document.querySelector("[data-status]").textContent = status;
})();
