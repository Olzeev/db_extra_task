document.addEventListener("DOMContentLoaded", () => {
    for (const checkbox of document.querySelectorAll("[data-expiration-date]")) {
        const expiration = document.getElementById(checkbox.dataset.expirationDate);

        function updateExpiration() {
            expiration.disabled = checkbox.checked;
            expiration.required = !checkbox.checked;
        }

        checkbox.addEventListener("change", updateExpiration);
        updateExpiration();
    }

    for (const form of document.querySelectorAll("form[data-confirm-submit]")) {
        form.addEventListener("submit", (event) => {
            const approval = form.elements.namedItem("confirm");
            approval.value = "";
            if (window.confirm(form.dataset.confirmSubmit)) {
                approval.value = "yes";
            } else {
                event.preventDefault();
            }
        });
    }

    for (const form of document.querySelectorAll("form[data-pending-confirmation]")) {
        if (window.confirm(form.dataset.pendingConfirmation)) {
            form.elements.namedItem("confirm").value = "yes";
            form.requestSubmit();
        }
    }

    for (const picker of document.querySelectorAll("[data-employee-picker]")) {
        const search = picker.querySelector('input[type="search"]');
        const select = picker.querySelector("select");
        const empty = picker.querySelector(".employee-picker-empty");
        const options = Array.from(select.options);
        const normalize = (text) => text.toLocaleLowerCase("ru").replaceAll("ё", "е");

        function filterEmployees() {
            const terms = normalize(search.value).trim().split(/\s+/);
            const selected = select.value;
            const matches = options.filter((option) =>
                !option.value || terms.every((term) => normalize(option.textContent).includes(term))
            );
            select.replaceChildren(...matches);
            select.value = matches.some((option) => option.value === selected) ? selected : "";
            empty.hidden = matches.some((option) => option.value);
        }

        picker.querySelector(".employee-picker-search").hidden = false;
        search.addEventListener("input", filterEmployees);
        filterEmployees();
    }
});
