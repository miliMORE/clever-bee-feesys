(function () {
  var menu = document.getElementById('app-menu');
  if (!menu) return;
  var panel = document.getElementById('menu-panel');
  var closeBtn = document.getElementById('menu-close');
  var summary = menu.querySelector('summary');

  function closeMenu() {
    menu.open = false;
    if (panel) panel.classList.remove('is-overlay');
    if (summary) summary.focus();
  }

  menu.addEventListener('toggle', function () {
    if (!menu.open) {
      if (panel) panel.classList.remove('is-overlay');
      return;
    }
    if (panel) panel.classList.add('is-overlay');
    var focusAt = closeBtn || (panel && panel.querySelector('a, button'));
    if (focusAt) focusAt.focus();
  });

  if (closeBtn) closeBtn.addEventListener('click', closeMenu);

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && menu.open) closeMenu();
  });
})();
