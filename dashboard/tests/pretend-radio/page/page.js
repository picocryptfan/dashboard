const log = t => document.getElementById("log").textContent = t, tried = {};
radioPage.onmessage = m => log("The radio says: " + JSON.stringify(m) + " Look: " + document.documentElement.dataset.look + ", units: " + document.documentElement.dataset.units);
document.getElementById("b").onclick = () => radioPage.send({ask: "name"});
document.addEventListener("visibilitychange", () => radioPage.send({visible: document.visibilityState}));
const attempt = (name, f) => f().then(() => tried[name] = "got through").catch(() => tried[name] = "blocked");
Promise.all([attempt("internet", () => fetch("https://example.org/")), attempt("outside", () => fetch("../connector.py")), attempt("port", () => fetch("http://127.0.0.1:4532/")),
  attempt("file", () => fetch("file:///etc/hostname"))]).then(() => radioPage.send({ask: "name", tried}));
