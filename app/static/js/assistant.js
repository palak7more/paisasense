// Talk to PaisaSense: speak a question (Web Speech API) and hear the reply.
// Everything is optional: without browser support the page is a normal form.
(function () {
  const form = document.getElementById("ask-form");
  if (!form) return;
  const input = document.getElementById("question");
  const mic = document.getElementById("mic");
  const status = document.getElementById("voice-status");
  const speakRow = document.getElementById("speak-row");
  const speakBox = document.getElementById("speak-replies");
  const lang = form.dataset.speechLang || "en-IN";

  const latest = document.getElementById("latest");
  if (latest) latest.scrollIntoView({ block: "end" });

  // Reading replies aloud.
  if ("speechSynthesis" in window) {
    speakRow.hidden = false;
    speakBox.checked = localStorage.getItem("ps-speak") === "yes";
    speakBox.addEventListener("change", () => {
      localStorage.setItem("ps-speak", speakBox.checked ? "yes" : "no");
      if (!speakBox.checked) speechSynthesis.cancel();
    });
    const reply = document.querySelector("[data-speak]");
    if (reply && speakBox.checked && sessionStorage.getItem("ps-spoken") !== reply.textContent) {
      sessionStorage.setItem("ps-spoken", reply.textContent);
      const text = reply.textContent.replace(/₹/g, " rupees ");
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = /[ऀ-ॿ]/.test(text) ? (lang === "mr-IN" ? "mr-IN" : "hi-IN") : lang;
      speechSynthesis.speak(utterance);
    }
  }

  // Speaking a question.
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return;
  mic.hidden = false;
  let listening = null;

  mic.addEventListener("click", () => {
    if (listening) { listening.stop(); return; }
    const rec = new Recognition();
    rec.lang = lang;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    listening = rec;
    mic.classList.add("listening");
    status.textContent = "Listening… (your browser's speech service turns your voice into text)";
    rec.onresult = (event) => {
      let text = "";
      for (const result of event.results) text += result[0].transcript;
      input.value = text;
      if (event.results[event.results.length - 1].isFinal) {
        status.textContent = "Sending…";
        form.requestSubmit();
      }
    };
    rec.onerror = (event) => {
      status.textContent = event.error === "not-allowed"
        ? "Microphone permission was refused. You can type instead."
        : "Could not hear that. Please try again or type.";
    };
    rec.onend = () => { listening = null; mic.classList.remove("listening"); if (status.textContent.startsWith("Listening")) status.textContent = ""; };
    rec.start();
  });
})();
