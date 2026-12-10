const el = (id) => document.getElementById(id);
const wait = async (check) => {
  for (let i = 0; i < 100; i++) {
    try {
      if (check()) return;
    } catch {
      /* Waiting for the first render. */
    }
    await new Promise((r) => setTimeout(r, 30));
  }
  throw Error("Timed out: " + check + "; status: " + el("status").textContent);
};
await wait(() => el("passage").innerText === "Café  🪴\tCafé\n");
const click = (n) => document.querySelector('[data-nodes="' + n + '"]').click();
click(3);
await wait(() => JSON.parse(el("details").textContent)[0].node === 3);
if (JSON.parse(el("details").textContent)[0].features.lemma !== "café")
  throw Error("lemma");
el("toggle").click();
await wait(() => el("selected").textContent.endsWith("3"));
click(1);
await wait(() => JSON.parse(el("details").textContent)[0].node === 1);
el("toggle").click();
await wait(() => el("selected").textContent.endsWith("1, 3"));
el("sections").value = 8;
el("sections").dispatchEvent(new Event("change"));
await wait(() => el("passage").innerText === "שָׁלוֹם\u00a0e\u0301 <&>");
el("query").value = "section\n  word lemma=café";
el("search").requestSubmit();
await wait(() => el("hits").textContent === "7 · 17 · 3");
el("hits").lastChild.click();
await wait(() => JSON.parse(el("details").textContent).length === 2);
return {
  text: el("passage").textContent,
  selection: el("selected").textContent,
  tuples: [...el("hits").children].map((b) => b.textContent),
};
