// Minimal client-side JavaScript for Credit Invoice Tracker
// Currently only sets min date for date inputs to today

document.addEventListener('DOMContentLoaded', function() {
    // Set minimum date for all date inputs to today
    const dateInputs = document.querySelectorAll('input[type="date"]');
    const today = new Date().toISOString().split('T')[0];

    dateInputs.forEach(function(input) {
        if (!input.hasAttribute('min')) {
            input.setAttribute('min', today);
        }
        if (!input.value) {
            input.value = today;
        }
    });

    // Confirm before marking as paid
    const payForms = document.querySelectorAll('form[action*="/pay"]');
    payForms.forEach(function(form) {
        form.addEventListener('submit', function(e) {
            if (!confirm('Mark this invoice as paid? This will remove it from the active list.')) {
                e.preventDefault();
            }
        });
    });

    // Confirm before account deletion
    const deleteForm = document.querySelector('form[action="/account/delete"]');
    if (deleteForm) {
        deleteForm.addEventListener('submit', function(e) {
            if (!confirm('Are you sure you want to permanently delete your account and all data? This cannot be undone.')) {
                e.preventDefault();
            }
        });
    }
});