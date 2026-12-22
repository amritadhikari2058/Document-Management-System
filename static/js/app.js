/* PharmaDMS - progressive enhancements (vanilla JS, no dependencies). */
(function () {
  "use strict";

  // Show / hide password on the sign-in form.
  document.querySelectorAll("[data-dms-password-toggle]").forEach(function (button) {
    var field = button.parentElement.querySelector("input");

    if (!field) {
      return;
    }

    button.addEventListener("click", function () {
      var showing = field.getAttribute("type") === "text";

      field.setAttribute("type", showing ? "password" : "text");
      button.setAttribute("aria-pressed", showing ? "false" : "true");
      button.setAttribute("aria-label", showing ? "Show password" : "Hide password");

      var icon = button.querySelector("i");

      if (icon) {
        icon.classList.toggle("bi-eye", showing);
        icon.classList.toggle("bi-eye-slash", !showing);
      }

      field.focus();
    });
  });
})();
