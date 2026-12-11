(() => {
  "use strict";

  const query = new URLSearchParams(window.location.search);
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  let token = fragment.get("token") || query.get("token") || "";
  // Fragment links also keep the secret out of the initial HTTP request.
  // Clear either form immediately; never store or print the invitation secret.
  window.history.replaceState(null, "", window.location.pathname);

  const form = document.getElementById("owner-form");
  const submit = document.getElementById("submit");
  const message = document.getElementById("message");
  const password = document.getElementById("password");

  function showError(detail) {
    message.textContent = detail;
    message.hidden = false;
  }

  if (!token) {
    showError("Open your one-time setup link to continue.");
    return;
  }
  submit.disabled = false;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity() || submit.disabled) return;
    submit.disabled = true;
    submit.textContent = "Setting up…";
    message.hidden = true;
    try {
      const response = await fetch("/api/setup-owner", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        referrerPolicy: "no-referrer",
        body: JSON.stringify({
          token,
          email: document.getElementById("email").value.trim(),
          name: document.getElementById("name").value.trim(),
          password: password.value,
        }),
      });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        throw new Error(
          typeof result.detail === "string"
            ? result.detail
            : "Account setup failed. Check your details and try again.",
        );
      }
      token = "";
      password.value = "";
      window.location.replace("/studio.html");
    } catch (error) {
      showError(error instanceof TypeError ? "Could not connect. Try again." : error.message);
      submit.disabled = false;
      submit.textContent = "Set up owner account";
    }
  });
})();
