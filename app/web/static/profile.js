"use strict";

const profileSettings = document.querySelector("[data-profile-settings]");
profileSettings.addEventListener("change", ({ target }) => {
  if (target.name === "theme" || target.name === "accent") {
    document.documentElement.dataset[target.name] = target.value;
  }
});

const photo = document.querySelector("[data-profile-photo]");
const upload = photo.querySelector("[data-profile-photo-upload]");
const fileInput = upload.querySelector('input[type="file"]');
const uploadButton = upload.querySelector('button[type="submit"]');
const remove = photo.querySelector("[data-profile-photo-remove]");
const removeButton = remove.querySelector('button[type="submit"]');
const image = photo.querySelector("[data-profile-photo-image]");
const initials = photo.querySelector("[data-profile-photo-initials]");
const photoStatus = photo.querySelector("[data-profile-photo-status]");
const allowedFormats = new Set(["image/jpeg", "image/png", "image/webp"]);
const maxPhotoBytes = 10 * 1024 * 1024;

function reportPhotoStatus(message, error = false) {
  photoStatus.textContent = message;
  photoStatus.toggleAttribute("data-error", error);
}

upload.addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = fileInput.files[0];
  if (!file || uploadButton.disabled) return;
  if (!allowedFormats.has(file.type)) {
    reportPhotoStatus("Choose a JPEG, PNG, or WebP photo.", true);
    return;
  }
  if (file.size > maxPhotoBytes) {
    reportPhotoStatus("Choose a photo smaller than 10 MB.", true);
    return;
  }

  fileInput.disabled = uploadButton.disabled = removeButton.disabled = true;
  reportPhotoStatus("Saving photo…");
  try {
    const response = await fetch("/profile/avatar", {
      method: "POST",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
      headers: {
        "Content-Type": file.type,
        "X-CSRF-Token": upload.elements.csrf_token.value,
      },
      body: file,
    });
    if (response.status !== 204) {
      const result = await response.json().catch(() => null);
      const message = [401, 403].includes(response.status)
        ? "Sign in again and reopen Profile."
        : typeof result?.detail === "string" ? result.detail : "Couldn’t save your photo. Try again.";
      reportPhotoStatus(message, true);
      return;
    }

    image.src = `/profile/avatar?v=${Date.now()}`;
    image.hidden = false;
    initials.hidden = true;
    remove.hidden = false;
    upload.reset();
    reportPhotoStatus("Photo saved.");
  } catch {
    reportPhotoStatus("Couldn’t save your photo. Check the connection and try again.", true);
  } finally {
    fileInput.disabled = uploadButton.disabled = removeButton.disabled = false;
  }
});

upload.hidden = false;
