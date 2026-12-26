// Board lists: newest or oldest first.
document.querySelectorAll('[data-sort]').forEach((button) => button.addEventListener('click', () => {
  const table = button.closest('table'), th = button.closest('th');
  const up = th.getAttribute('aria-sort') === 'descending';
  th.setAttribute('aria-sort', up ? 'ascending' : 'descending');
  const body = table.tBodies[0];
  const rows = [...body.rows].sort((a, b) => a.querySelector('.date').dataset.date.localeCompare(b.querySelector('.date').dataset.date) * (up ? 1 : -1));
  body.append(...rows);
}));
