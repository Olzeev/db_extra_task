document.addEventListener("DOMContentLoaded", () => {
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
