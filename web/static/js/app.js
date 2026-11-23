"use strict";
document.addEventListener("DOMContentLoaded", () => {
  const input = document.querySelector('input[type="file"][name="image"]');
  const preview = document.getElementById("upload-preview");
  let previewURL;
  if (input && preview) {
    input.accept = "image/jpeg,image/png";
    input.addEventListener("change", () => {
      if (previewURL) URL.revokeObjectURL(previewURL);
      const file = input.files[0];
      if (!file || !["image/jpeg", "image/png"].includes(file.type) || file.size > 10 * 1024 * 1024) {
        preview.classList.add("d-none");
        return;
      }
      previewURL = URL.createObjectURL(file);
      preview.src = previewURL;
      preview.classList.remove("d-none");
    });
  }
});
document.addEventListener("htmx:configRequest", (event) => {
  const token = document.querySelector('input[name="csrfmiddlewaretoken"]');
  if (token) event.detail.headers["X-CSRFToken"] = token.value;
});
for (const name of ["htmx:responseError", "htmx:sendError", "htmx:timeout"]) {
  document.addEventListener(name, () => document.getElementById("network-error")?.classList.remove("d-none"));
}
