"use strict";
window.Tuni = (() => {
  function cookie(name) {
    return document.cookie.split("; ").find(part => part.startsWith(name + "="))?.split("=")[1] ?? "";
  }

  async function request(path, payload) {
    const state = payload === undefined ? {} : {
      method: "POST", body: JSON.stringify(payload),
      headers: {"Content-Type": "application/json", "X-CSRFToken": decodeURIComponent(cookie("csrftoken"))},
    };
    const response = await fetch(path, {...state, credentials: "same-origin"});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message = data.detail || Object.values(data).flat().join(" ") || "La demande a échoué.";
      throw new Error(message);
    }
    return data;
  }

  function message(id, text, level = "") {
    const node = document.getElementById(id);
    if (!node) return;
    node.hidden = !text;
    node.className = `msg ${level}`.trim();
    node.textContent = text;
  }

  function bytes(value) {
    const base = value.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(value.length / 4) * 4, "=");
    return Uint8Array.from(atob(base), char => char.charCodeAt(0));
  }

  function encode(buffer) {
    return btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  async function passkey(action, username) {
    if (!window.PublicKeyCredential || !navigator.credentials) throw new Error("Ce navigateur ne propose pas WebAuthn ici.");
    const prefix = `/api/auth/passkey/${action}/`;
    const publicKey = await request(prefix + "options/", username ? {username} : {});
    publicKey.challenge = bytes(publicKey.challenge);
    const registration = action === "register";
    if (registration) publicKey.user.id = bytes(publicKey.user.id);
    for (const list of [publicKey.excludeCredentials, publicKey.allowCredentials]) {
      if (list) for (const credential of list) credential.id = bytes(credential.id);
    }
    const credential = registration ? await navigator.credentials.create({publicKey}) : await navigator.credentials.get({publicKey});
    if (!credential) throw new Error("Demande passkey annulée.");
    const assertion = {clientDataJSON: encode(credential.response.clientDataJSON)};
    if (registration) {
      assertion.attestationObject = encode(credential.response.attestationObject);
      if (credential.response.getTransports) assertion.transports = credential.response.getTransports();
    } else {
      assertion.authenticatorData = encode(credential.response.authenticatorData);
      assertion.signature = encode(credential.response.signature);
      if (credential.response.userHandle) assertion.userHandle = encode(credential.response.userHandle);
    }
    return request(prefix + "verify/", {
      id: credential.id, rawId: encode(credential.rawId), type: credential.type, response: assertion,
      clientExtensionResults: credential.getClientExtensionResults(),
    });
  }

  document.querySelector("[data-passkey-create]")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await passkey("register");
      message("identity-message", "Passkey enregistrée.");
      const profile = await request("/api/auth/profile/");
      document.getElementById("identity-state").textContent = profile.identity_verified
        ? "Identité de simulation vérifiée." : "Identité de simulation à vérifier.";
    } catch (error) {
      message("identity-message", error.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  document.querySelector("[data-passkey-login]")?.addEventListener("click", async event => {
    const username = document.getElementById("username").value.trim();
    if (!username) { message("identity-message", "Saisissez votre identifiant.", "error"); return; }
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await passkey("login", username);
      location.replace("/");
    } catch (error) {
      message("identity-message", error.message, "error");
    } finally {
      button.disabled = false;
    }
  });

  return {request, message};
})();
