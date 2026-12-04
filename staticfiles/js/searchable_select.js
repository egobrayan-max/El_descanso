(function () {
    'use strict';

    function normalize(value) {
        return value
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '')
            .toLocaleLowerCase('es-CO');
    }

    function setupSearch(select) {
        const originalOptions = Array.from(select.options).map(option => option.cloneNode(true));
        const input = document.createElement('input');
        const help = document.createElement('div');
        const results = document.createElement('div');
        const label = select.dataset.searchLabel || 'Buscar';
        const selectedInitially = select.value;

        input.type = 'search';
        input.className = 'form-control mb-2';
        input.id = `${select.id}-search`;
        input.placeholder = `Escribe el nombre o número de ${label.toLowerCase()}...`;
        input.autocomplete = 'off';
        input.setAttribute('aria-label', `${label} por nombre o número`);
        input.required = select.required;

        select.required = false;
        select.classList.add('visually-hidden');

        help.className = 'form-text mb-2';
        help.setAttribute('aria-live', 'polite');
        results.className = 'list-group searchable-select-results mb-2';
        results.setAttribute('role', 'listbox');

        select.parentElement.insertBefore(input, select);
        select.parentElement.insertBefore(help, select);
        select.parentElement.insertBefore(results, select);
        const selectedOption = selectedInitially
            ? originalOptions.find(option => option.value === selectedInitially)
            : null;
        if (selectedOption) input.value = selectedOption.textContent.trim();

        function filterOptions() {
            const query = normalize(input.value.trim());
            const compactQuery = query.replace(/[^a-z0-9]/g, '');
            const matches = originalOptions.filter(option => {
                if (!option.value) return true;
                if (!query) return select.dataset.showAll === 'true' || option.value === selectedInitially;
                const text = normalize(option.dataset.search || option.textContent);
                const compactText = text.replace(/[^a-z0-9]/g, '');
                return !query || text.includes(query) || compactText.includes(compactQuery);
            });

            select.replaceChildren(...matches.map(option => option.cloneNode(true)));
            if (!query && selectedInitially) select.value = selectedInitially;

            results.replaceChildren();
            matches.filter(option => option.value).forEach(option => {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'list-group-item list-group-item-action text-start';
                button.textContent = option.textContent.trim();
                button.disabled = option.disabled;
                button.setAttribute('role', 'option');
                button.addEventListener('click', () => {
                    select.value = option.value;
                    input.value = option.textContent.trim();
                    input.required = false;
                    input.setCustomValidity('');
                    results.replaceChildren();
                    help.textContent = `${label} seleccionado.`;
                    select.dispatchEvent(new Event('change', { bubbles: true }));
                });
                results.appendChild(button);
            });

            const count = matches.filter(option => option.value).length;
            help.textContent = query
                ? `${count} resultado${count === 1 ? '' : 's'}.`
                : `Escribe la primera letra para buscar ${label.toLowerCase()}.`;
            if (!select.value || query) {
                input.required = !select.value;
                if (query && !select.value) select.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }

        input.addEventListener('input', () => {
            select.value = '';
            input.required = true;
            filterOptions();
        });
        filterOptions();
    }

    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('select[data-searchable-select]').forEach(setupSearch);
    });
})();
