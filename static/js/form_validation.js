(function () {
    'use strict';

    function setupFieldValidation() {
        document.querySelectorAll('[data-letters-only]').forEach(input => {
            input.addEventListener('input', () => {
                input.value = input.value.replace(/[^\p{L}\s'’-]/gu, '');
            });
        });

        document.querySelectorAll('[data-digits-only]').forEach(input => {
            input.addEventListener('input', () => {
                input.value = input.value.replace(/\D/g, '');
            });
        });

        document.querySelectorAll('[data-password-toggle]').forEach(button => {
            const input = document.getElementById(button.dataset.passwordToggle);
            if (!input) return;

            button.addEventListener('click', () => {
                const showing = input.type === 'text';
                input.type = showing ? 'password' : 'text';
                button.setAttribute('aria-pressed', String(!showing));
                button.setAttribute('aria-label', showing ? 'Mostrar contraseña' : 'Ocultar contraseña');
                button.innerHTML = showing ? '👁' : '🙈';
            });
        });
    }

    document.addEventListener('DOMContentLoaded', setupFieldValidation);
})();
