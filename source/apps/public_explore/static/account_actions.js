"use strict";

(() => {
  const T = window.TerraApp;
  if (!T) return;
  const {api, el} = T;
  const account = document.getElementById("account-dialog");
  const auth = document.getElementById("auth");
  if (!account || !auth) return;
  let activeUser = null, session = {}, mode = "login", dialogGeneration = 0;

  function field(labelText, type, autocomplete) {
    const input = el("input");
    input.type = type;
    input.required = true;
    input.autocomplete = autocomplete;
    input.maxLength = 200;
    const label = el("label", labelText);
    label.append(input);
    return {input, label};
  }
  function button(label, type = "submit") {
    const result = el("button", label);
    result.type = type;
    return result;
  }
  function changed(action) {
    window.dispatchEvent(new CustomEvent("terra:account-changed", {detail: {action}}));
  }

  const actions = el("div", undefined, "account-actions");
  const recovery = el("details", undefined, "account-extra");
  recovery.append(el("summary", "Recovery code"));
  const recoveryHint = el("p", "Save a code to reset your password if you lose it.", "meta");
  const recoveryForm = el("form", undefined, "account-action-form");
  const recoveryPassword = field("Confirm password", "password", "current-password");
  const createCode = button("Create recovery code");
  const recoveryStatus = el("p", "", "account-action-status");
  recoveryStatus.setAttribute("role", "status");
  const codeBox = el("div", undefined, "recovery-code-result");
  codeBox.hidden = true;
  const codeField = el("textarea");
  codeField.readOnly = true;
  codeField.rows = 2;
  codeField.setAttribute("aria-label", "Your recovery code");
  const selectCode = button("Select code", "button");
  selectCode.onclick = () => { codeField.focus(); codeField.select(); };
  codeBox.append(el("p", "Keep this somewhere private. It is shown once and works once.", "meta"), codeField, selectCode);
  recoveryForm.append(recoveryPassword.label, createCode, recoveryStatus);
  recovery.append(recoveryHint, recoveryForm, codeBox);
  recoveryForm.onsubmit = async event => {
    event.preventDefault();
    if (!recoveryForm.reportValidity()) return;
    const owner = T.user()?.id;
    const generation = dialogGeneration;
    createCode.disabled = true;
    recoveryStatus.textContent = "";
    try {
      const data = await api("/account/recovery-code", "POST", {current: recoveryPassword.input.value});
      if (!account.open || owner !== T.user()?.id || generation !== dialogGeneration) return;
      recoveryPassword.input.value = "";
      codeField.value = data.code;
      codeBox.hidden = false;
      session.recovery_code_configured = true;
      recoveryHint.textContent = "Your new code replaces any previous code.";
      createCode.textContent = "Replace recovery code";
    } catch (error) {
      if (owner === T.user()?.id && account.open) recoveryStatus.textContent = error.message;
    } finally {
      createCode.disabled = false;
    }
  };

  const removal = el("details", undefined, "account-extra");
  removal.append(el("summary", "Delete account"),
    el("p", "Deletes your account, notes, files and private drafts. Published places stay without your account. Other people's contributions stay.", "meta"),
    el("p", "Export your records first if you want a copy.", "meta"));
  const deleteForm = el("form", undefined, "account-action-form");
  const deletePassword = field("Password to delete account", "password", "current-password");
  const confirmed = el("input");
  confirmed.type = "checkbox";
  confirmed.required = true;
  const confirmLabel = el("label", undefined, "account-confirm");
  confirmLabel.append(confirmed, "Delete my account permanently");
  const deleteButton = button("Delete my account");
  deleteButton.className = "danger";
  const deleteStatus = el("p", "", "account-action-status");
  deleteStatus.setAttribute("role", "status");
  deleteForm.append(deletePassword.label, confirmLabel, deleteButton, deleteStatus);
  deleteForm.onsubmit = async event => {
    event.preventDefault();
    if (!deleteForm.reportValidity()) return;
    const owner = T.user()?.id;
    deleteButton.disabled = true;
    deleteStatus.textContent = "";
    try {
      await api("/account", "DELETE", {current: deletePassword.input.value, confirmed: confirmed.checked});
      clearPrivateFields();
      if (owner === T.user()?.id) changed("deleted");
    } catch (error) {
      if (owner === T.user()?.id && account.open) deleteStatus.textContent = error.message;
    } finally {
      deleteButton.disabled = false;
    }
  };
  removal.append(deleteForm);
  actions.append(recovery, removal);
  account.insertBefore(actions, document.getElementById("logout"));

  const publicRecovery = el("details", undefined, "account-extra account-code-reset");
  publicRecovery.append(el("summary", "Use recovery code"));
  const resetForm = el("form", undefined, "account-action-form");
  const resetEmail = field("Recovery email", "email", "email");
  resetEmail.input.maxLength = 254;
  const resetCode = field("Recovery code", "text", "off");
  resetCode.input.spellcheck = false;
  const resetPassword = field("New password for recovery", "password", "new-password");
  resetPassword.input.minLength = 12;
  const resetButton = button("Reset with code");
  const resetStatus = el("p", "", "account-action-status");
  resetStatus.setAttribute("role", "status");
  resetForm.append(resetEmail.label, resetCode.label, resetPassword.label, resetButton, resetStatus);
  publicRecovery.append(el("p", "Use the code you previously saved from Account.", "meta"), resetForm);
  // Kept outside the existing sign-in form to avoid nested HTML forms.
  auth.append(publicRecovery);
  resetForm.onsubmit = async event => {
    event.preventDefault();
    if (!resetForm.reportValidity()) return;
    resetButton.disabled = true;
    resetStatus.textContent = "";
    try {
      await api("/recover-account", "POST", {email: resetEmail.input.value, code: resetCode.input.value, password: resetPassword.input.value});
      resetForm.reset();
      publicRecovery.open = false;
      changed("recovered");
    } catch (error) {
      if (auth.open) resetStatus.textContent = error.message;
    } finally {
      resetButton.disabled = false;
    }
  };

  function clearPrivateFields() {
    dialogGeneration += 1;
    recoveryForm.reset();
    deleteForm.reset();
    resetForm.reset();
    codeField.value = "";
    codeBox.hidden = true;
    recoveryStatus.textContent = deleteStatus.textContent = resetStatus.textContent = "";
    recovery.open = removal.open = publicRecovery.open = false;
  }
  account.addEventListener("close", clearPrivateFields);
  auth.addEventListener("close", () => { resetForm.reset(); resetStatus.textContent = ""; publicRecovery.open = false; });
  window.addEventListener("pagehide", clearPrivateFields);
  window.TerraAccount = {
    sync(value = {}) {
      const next = value.user?.id || null;
      if (next !== activeUser) clearPrivateFields();
      activeUser = next;
      session = value;
      actions.hidden = !next;
      publicRecovery.hidden = mode !== "login" || !value.recovery_code_available;
      recoveryHint.textContent = value.recovery_code_configured
        ? "A code is saved. Creating a new one replaces it."
        : "Save a code to reset your password if you lose it.";
      createCode.textContent = value.recovery_code_configured ? "Replace recovery code" : "Create recovery code";
    },
    authMode(value) {
      mode = value;
      publicRecovery.hidden = value !== "login" || !session.recovery_code_available;
      if (publicRecovery.hidden) { resetForm.reset(); publicRecovery.open = false; }
    },
  };
  window.TerraAccount.sync(T.session?.() || {});
})();
