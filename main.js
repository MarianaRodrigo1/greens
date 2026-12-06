const schedules = {
  winter: { 0: [10, 23], 1: [10, 23], 2: [10, 23], 3: [10, 23], 4: [10, 23], 5: [10, 25], 6: [10, 25] },
  summer: { 0: [10, 25], 1: [10, 25], 2: [10, 25], 3: [10, 25], 4: [10, 25], 5: [10, 26], 6: [10, 26] }
};

function seasonFor(date) {
  const month = date.getMonth();
  return month >= 3 && month <= 9 ? "summer" : "winter";
}

function closeIfOpen(date) {
  const mins = date.getHours() * 60 + date.getMinutes();
  const today = schedules[seasonFor(date)][date.getDay()];
  if (mins >= today[0] * 60 && mins < Math.min(today[1], 24) * 60) return today[1];
  const prevDate = new Date(date);
  prevDate.setDate(prevDate.getDate() - 1);
  const prev = schedules[seasonFor(prevDate)][prevDate.getDay()];
  if (prev[1] > 24 && mins < (prev[1] - 24) * 60) return prev[1];
  return null;
}

function formatHour(hour) {
  const h = hour >= 24 ? hour - 24 : hour;
  return `${String(h).padStart(2, "0")}h`;
}

function formatDate(value) {
  const [year, month, day] = String(value).split("-");
  if (!year || !month || !day) return value;
  return `${day}/${month}/${year}`;
}

function paintOpenPill() {
  const pill = document.querySelector("[data-open-pill]");
  if (!pill) return;
  const now = new Date();
  const close = closeIfOpen(now);
  if (close == null) {
    pill.textContent = "Fechado agora · abre às 10h";
    pill.classList.remove("is-open");
    return;
  }
  pill.textContent = `Aberto agora · até às ${formatHour(close)}`;
  pill.classList.add("is-open");
}

function setupNav() {
  const nav = document.querySelector("[data-nav]");
  const toggle = document.querySelector("[data-menu-toggle]");
  const drawer = document.getElementById("menu-movel");
  if (!nav || !toggle || !drawer) return;
  const staySolid = nav.hasAttribute("data-solid");
  const onScroll = () => {
    if (!staySolid) nav.classList.toggle("is-solid", window.scrollY > 24);
  };
  onScroll();
  window.addEventListener("scroll", onScroll, { passive: true });

  drawer.inert = true;

  const setOpen = (open, returnFocus = true) => {
    toggle.setAttribute("aria-expanded", String(open));
    toggle.querySelector(".sr").textContent = open ? "Fechar menu" : "Abrir menu";
    drawer.classList.toggle("is-open", open);
    drawer.setAttribute("aria-hidden", String(!open));
    drawer.inert = !open;
    nav.classList.toggle("is-open", open);
    document.body.style.overflow = open ? "hidden" : "";
    if (open) drawer.querySelector("a")?.focus();
    else if (returnFocus) toggle.focus();
  };

  toggle.addEventListener("click", () => setOpen(toggle.getAttribute("aria-expanded") !== "true"));
  drawer.querySelectorAll("a").forEach((link) => link.addEventListener("click", () => setOpen(false, false)));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && toggle.getAttribute("aria-expanded") === "true") setOpen(false);
  });
}

function setupReveal() {
  const nodes = [...document.querySelectorAll(".reveal")];
  if (!nodes.length) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduce || !("IntersectionObserver" in window)) {
    nodes.forEach((node) => node.classList.add("is-in"));
    return;
  }
  const groups = new Map();
  nodes.forEach((node) => {
    const key = node.parentElement;
    const index = groups.get(key) || 0;
    groups.set(key, index + 1);
    if (index) node.style.transitionDelay = `${Math.min(index, 5) * 70}ms`;
  });
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add("is-in");
      observer.unobserve(entry.target);
    });
  }, { threshold: 0, rootMargin: "0px 0px -4% 0px" });
  nodes.forEach((node) => observer.observe(node));
}

function setupHours() {
  const root = document.querySelector("[data-hours]");
  if (!root) return;
  const buttons = [...root.querySelectorAll("[data-season]")];
  const panels = [...root.querySelectorAll("[data-panel]")];
  const note = root.querySelector("[data-hours-note]");
  const current = seasonFor(new Date());
  const hourNotes = {
    winter: "Segunda a quinta e domingo até às 23h. Sexta e sábado até à 01h.",
    summer: "Domingo a quinta até à 01h. Sexta e sábado até às 02h."
  };

  const show = (season) => {
    buttons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.season === season)));
    panels.forEach((panel) => { panel.hidden = panel.dataset.panel !== season; });
    if (!note) return;
    const name = season === "winter" ? "inverno" : "verão";
    const when = season === current
      ? "em vigor nesta altura do ano"
      : season === "winter" ? "de novembro a março" : "de abril a outubro";
    note.textContent = `Horário de ${name}, ${when}. ${hourNotes[season]}`;
  };

  show(current);
  buttons.forEach((button) => button.addEventListener("click", () => show(button.dataset.season)));
}

function setupBooking() {
  const form = document.querySelector("[data-booking]");
  if (!form) return;
  const dateField = form.querySelector('[name="data"]');
  if (dateField) {
    const start = new Date();
    const end = new Date(start);
    end.setFullYear(end.getFullYear() + 1);
    const iso = (value) => {
      const month = String(value.getMonth() + 1).padStart(2, "0");
      const day = String(value.getDate()).padStart(2, "0");
      return `${value.getFullYear()}-${month}-${day}`;
    };
    dateField.min = iso(start);
    dateField.max = iso(end);
  }
  const status = form.querySelector("[data-form-status]");
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const date = formatDate(data.get("data"));
    const subject = `Marcação Green’s · ${data.get("tipo")} · ${date}`;
    const body = [
      "Pedido feito pelo site. Por favor, confirmar por telefone.",
      "",
      `Nome: ${data.get("nome")}`,
      `Telefone: ${data.get("telefone")}`,
      `Data: ${date}`,
      `Pessoas: ${data.get("pessoas")}`,
      `Pedido: ${data.get("tipo")}`,
      `Nota: ${data.get("nota") || "—"}`
    ].join("\n");
    window.location.href = `mailto:geral@greenbar.pt?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    if (status) status.hidden = false;
  });
}

function setupMap() {
  const frame = document.querySelector("[data-map]");
  if (!frame) return;
  const button = frame.querySelector("[data-map-load]");
  if (!button) return;
  button.addEventListener("click", () => {
    const iframe = document.createElement("iframe");
    iframe.title = "Mapa do Green’s no Parque Urbano de Tondela";
    iframe.referrerPolicy = "no-referrer-when-downgrade";
    iframe.src = "https://www.openstreetmap.org/export/embed.html?bbox=-8.0885%2C40.5164%2C-8.0728%2C40.5236&layer=mapnik&marker=40.520003%2C-8.080663";
    frame.replaceChildren(iframe);
  });
}

function setupGallery() {
  const dialog = document.querySelector("[data-lightbox]");
  if (!dialog) return;
  const image = dialog.querySelector("[data-lightbox-img]");
  const close = () => dialog.close();

  document.querySelectorAll(".shot").forEach((shot) => {
    shot.addEventListener("click", () => {
      image.src = shot.dataset.full;
      image.alt = shot.dataset.alt || "";
      dialog.showModal();
    });
  });

  dialog.querySelector("[data-lightbox-close]").addEventListener("click", close);
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) close();
  });
}

document.querySelectorAll("[data-year]").forEach((node) => {
  node.textContent = String(new Date().getFullYear());
});

paintOpenPill();
setupNav();
setupReveal();
setupHours();
setupBooking();
setupGallery();
setupMap();
