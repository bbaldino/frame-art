// Star/pin/remove without a full page load, so the page keeps its scroll position.
// Without JavaScript the forms still work: the redirect lands on the card's anchor.
// Resolves to the card now on the page (the old one, if the work left the filter).
async function submitAction(form, submitter) {
  const card = form.closest("article.card");
  card.classList.add("updating");
  try {
    // The POST redirects back to this page, so the response is the fresh page.
    const resp = await fetch(form.action, {
      method: "POST",
      body: new FormData(form, submitter),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const page = new DOMParser().parseFromString(await resp.text(), "text/html");
    const fresh = page.getElementById(card.id);
    if (fresh) {
      card.replaceWith(fresh);
      return fresh;
    }
    // The work no longer matches the page's filter (e.g. removed under "Library").
    card.classList.remove("updating");
    card.classList.add("gone");
    card.querySelector(".actions").textContent = "Updated; hidden by this filter";
    return card;
  } catch (err) {
    card.classList.remove("updating");
    form.submit(); // fall back to a normal post
    return card;
  }
}

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!form.closest(".actions") || form.closest("#viewer")) return;
  const card = form.closest("article.card");
  if (!card || !card.id) return;
  event.preventDefault();
  submitAction(form, event.submitter);
});

// Tag autocomplete on the Library. Without JavaScript the box still works:
// whatever is typed is submitted as one more tag. Suggestions carry a group
// (Kind, Source…), shown as headings.
const tagInput = document.getElementById("tag-input");
if (tagInput) {
  const form = tagInput.form;
  const list = document.getElementById("tag-suggest");
  const url = tagInput.dataset.suggest || "/library/tags.json";
  let items = [];
  let options = []; // the <li>s that can be chosen, in the order shown
  let active = -1;
  let timer;
  let seq = 0;

  const close = () => {
    list.hidden = true;
    active = -1;
    tagInput.removeAttribute("aria-activedescendant");
  };

  const choose = (item) => {
    tagInput.value = item.tag;
    close();
    form.submit();
  };

  const highlight = (i) => {
    active = i;
    options.forEach((li, n) => li.setAttribute("aria-selected", n === i));
    if (i >= 0) {
      tagInput.setAttribute("aria-activedescendant", options[i].id);
      options[i].scrollIntoView({ block: "nearest" });
    }
  };

  const option = (item, n) => {
    const li = document.createElement("li");
    li.id = `tag-opt-${n}`;
    li.setAttribute("role", "option");
    const name = document.createElement("span");
    name.textContent = item.label ?? item.tag;
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent = item.group ? `${item.count}` : `${item.kind} · ${item.count}`;
    li.append(name, meta);
    // mousedown, not click: it fires before the input's blur closes the list.
    li.addEventListener("mousedown", (e) => {
      e.preventDefault();
      choose(item);
    });
    return li;
  };

  const show = () => {
    // Grouped suggestions: each group together, in the order groups first appear.
    const groups = [...new Set(items.map((item) => item.group))];
    const ordered = groups.flatMap((g) => items.filter((item) => item.group === g));
    const rows = [];
    let heading;
    items = ordered;
    options = ordered.map((item, n) => {
      if (item.group && item.group !== heading) {
        heading = item.group;
        const h = document.createElement("li");
        h.className = "group";
        h.setAttribute("role", "presentation");
        h.textContent = heading;
        rows.push(h);
      }
      const li = option(item, n);
      rows.push(li);
      return li;
    });
    list.replaceChildren(...rows);
    list.hidden = items.length === 0;
    highlight(-1);
  };

  const fetchSuggestions = async () => {
    // The page's whole filter, so each count is what choosing the tag shows.
    const params = new URLSearchParams();
    for (const el of form.elements) {
      if (!el.name || el === tagInput || !el.value) continue;
      if ((el.type === "checkbox" || el.type === "radio") && !el.checked) continue;
      params.append(el.name, el.value);
    }
    params.set("typed", tagInput.value.trim());
    const mine = ++seq;
    try {
      const resp = await fetch(`${url}?${params}`);
      if (!resp.ok || mine !== seq) return;
      items = await resp.json();
      if (mine === seq && document.activeElement === tagInput) show();
    } catch {
      // Suggestions are a convenience; typing a tag still works.
    }
  };

  tagInput.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(fetchSuggestions, 120);
  });
  tagInput.addEventListener("focus", fetchSuggestions);
  tagInput.addEventListener("blur", close);
  tagInput.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      highlight((active + 1) % items.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      highlight(active <= 0 ? items.length - 1 : active - 1);
    } else if (e.key === "Enter" && active >= 0) {
      e.preventDefault();
      choose(items[active]);
    } else if (e.key === "Escape") {
      close();
    }
  });
}

// A closer look: click a card's picture to see it large; arrows step through
// the cards, loading the next or previous page into the grid when they run
// out. Esc or a click on the picture closes it. The card's buttons come along
// (keys S star, P pin, R remove, A add or put back, N skip), acting on the card
// behind. Adding or skipping moves on to the next work, for a quick review.
const viewer = document.getElementById("viewer");
if (viewer) {
  const big = viewer.querySelector("img");
  const caption = viewer.querySelector(".viewer-caption");
  const actions = viewer.querySelector(".viewer-actions");
  let cards = []; // card ids: a card is replaced whenever its buttons are used
  let index = -1;
  let busy = false;
  let loading = false;
  // Pages not yet in the grid, from the pager's links.
  const pagerLink = (doc, dir) => doc.querySelector(`nav.pager a[data-dir="${dir}"]`)?.href;
  let prevPage = pagerLink(document, "prev");
  let nextPage = pagerLink(document, "next");

  const collect = () =>
    [...document.querySelectorAll(".card")]
      .filter((c) => c.id && c.querySelector("img[data-full]"))
      .map((c) => c.id);

  const card = () => document.getElementById(cards[index]);

  const showActions = () => {
    const own = card()?.querySelector(".actions");
    actions.replaceChildren(...(own ? [own.cloneNode(true)] : []));
  };

  const show = (i) => {
    index = i;
    const small = card().querySelector("img[data-full]");
    // The thumbnail is cached, so show it at once and swap in the large one.
    big.src = small.currentSrc || small.src;
    big.alt = small.alt;
    const full = new Image();
    full.referrerPolicy = "no-referrer";
    const id = cards[index];
    full.onload = () => {
      if (cards[index] === id) big.src = full.src;
    };
    full.src = small.dataset.full;
    caption.replaceChildren(
      ...[".title", ".who"]
        .map((sel) => card().querySelector(sel)?.cloneNode(true))
        .filter(Boolean),
    );
    showActions();
  };

  // Press the matching button on the card itself, then refresh the copy.
  const act = async (button) => {
    const copies = [...actions.querySelectorAll("button")];
    const original = card()?.querySelectorAll(".actions button")[copies.indexOf(button)];
    if (!original || busy) return;
    busy = true;
    actions.classList.add("updating");
    const id = cards[index];
    await submitAction(original.form, original);
    busy = false;
    actions.classList.remove("updating");
    if (cards[index] !== id) return;
    showActions();
    if (["a", "n"].includes(original.dataset.key)) stepTo(1);
  };

  // Add a page's cards to the grid; returns how many were new.
  const loadPage = async (url, before) => {
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const doc = new DOMParser().parseFromString(await resp.text(), "text/html");
    const fresh = [...doc.querySelectorAll(".grid > .card")].filter(
      (c) => c.id && !document.getElementById(c.id),
    );
    const grid = document.querySelector(".grid");
    if (before) {
      grid.prepend(...fresh);
      prevPage = pagerLink(doc, "prev");
    } else {
      grid.append(...fresh);
      nextPage = pagerLink(doc, "next");
    }
    return fresh.filter((c) => c.querySelector("img[data-full]")).length;
  };

  const stepTo = async (d) => {
    const i = index + d;
    if (i >= 0 && i < cards.length) return show(i);
    const url = d < 0 ? prevPage : nextPage;
    if (!url || loading) return; // the first or last work
    loading = true;
    actions.classList.add("updating");
    try {
      const added = await loadPage(url, d < 0);
      cards = collect();
      if (added) show(d < 0 ? added - 1 : i);
    } catch {
      // Stay on this work; the pager still works.
    }
    loading = false;
    actions.classList.remove("updating");
  };

  document.addEventListener("click", (e) => {
    const img = e.target.closest(".card img[data-full]");
    if (!img) return;
    cards = collect();
    show(cards.indexOf(img.closest(".card").id));
    if (!viewer.open) viewer.showModal();
  });
  viewer.addEventListener("submit", (e) => {
    e.preventDefault();
    act(e.submitter);
  });
  viewer.addEventListener("click", (e) => {
    const step = e.target.closest("[data-step]");
    if (step) stepTo(Number(step.dataset.step));
    // The picture fills its area, so a click on it (or beside it) closes too.
    else if (e.target === viewer || e.target === big || e.target.closest("[data-close]"))
      viewer.close();
  });
  // On the document: a button press replaces the focused button, which can
  // leave focus outside the dialog.
  document.addEventListener("keydown", (e) => {
    if (!viewer.open || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "ArrowRight") stepTo(1);
    else if (e.key === "ArrowLeft") stepTo(-1);
    else {
      const button = actions.querySelector(`button[data-key="${e.key.toLowerCase()}"]`);
      if (button) act(button);
    }
  });
  viewer.addEventListener("close", () => {
    big.removeAttribute("src");
    // Leave the page at the work last looked at.
    card()?.scrollIntoView({ block: "center" });
  });
}

// The overview's TV panel: the buttons post without a page load, and while a
// request or an upload is in progress the panel refreshes itself every two
// seconds. Without JavaScript the buttons post and redirect as usual.
const tvPanel = () => document.getElementById("tv-status");
if (tvPanel()) {
  let timer;
  const refresh = async () => {
    clearTimeout(timer);
    try {
      const resp = await fetch("/tv/status");
      if (resp.ok) {
        const page = new DOMParser().parseFromString(await resp.text(), "text/html");
        const fresh = page.getElementById("tv-status");
        if (fresh) tvPanel().replaceWith(fresh);
      }
    } catch {
      // Try again on the next tick.
    }
    if (tvPanel().hasAttribute("data-live")) timer = setTimeout(refresh, 2000);
  };
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!form.closest("#tv-status")) return;
    event.preventDefault();
    form.querySelector("button").disabled = true;
    try {
      const resp = await fetch(form.action, { method: "POST" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    } catch {
      form.submit();
      return;
    }
    refresh();
  });
  if (tvPanel().hasAttribute("data-live")) timer = setTimeout(refresh, 2000);
}

// A work whose museum no longer serves its picture shows "No preview", not a
// broken image. Error events don't bubble, hence the capture; the sweep
// catches pictures that failed before this script ran.
function noPreview(img) {
  if (!img.src.includes("/work-image/") || img.dataset.broken) return;
  img.dataset.broken = "1";
  img.removeAttribute("data-full");
  img.src = "/static/noimg.svg";
}
document.addEventListener(
  "error",
  (e) => {
    if (e.target.tagName === "IMG") noPreview(e.target);
  },
  true,
);
document.querySelectorAll("img").forEach((img) => {
  if (img.complete && img.naturalWidth === 0 && img.getAttribute("src")) noPreview(img);
});
