(() => {
  "use strict";

  const companyInput = document.getElementById("company");
  const cityInput = document.getElementById("city");
  if (!companyInput) return;

  const fillers = Array.from(document.querySelectorAll("[data-salary-fill]"));
  fillers.forEach((btn) => {
    btn.addEventListener("click", () => {
      const company = btn.getAttribute("data-company") || "";
      const city = btn.getAttribute("data-city") || "";
      companyInput.value = company;
      if (cityInput) cityInput.value = city;

      document.querySelectorAll("[data-salary-fill]").forEach((chip) => {
        chip.classList.toggle("is-active", chip.getAttribute("data-company") === company);
      });

      companyInput.focus();
    });
  });
})();
