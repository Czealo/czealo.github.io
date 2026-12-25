(() => {
  'use strict';

  const root = document.documentElement;
  const dialog = document.getElementById('fufu-dialog');
  const openButtons = document.querySelectorAll('[data-fufu-open]');
  if (!dialog || !openButtons.length) return;

  const dialogImage = dialog.querySelector('[data-fufu-dialog-image]');
  const closeButton = dialog.querySelector('[data-fufu-close]');
  const supportsDialog = typeof dialog.showModal === 'function';
  let opener = null;

  function openImage(button) {
    const figure = button.closest('figure');
    const source = figure ? figure.querySelector('img') : null;
    if (!source) return;

    if (!supportsDialog) {
      window.open(source.src, '_blank', 'noopener');
      return;
    }

    if (dialogImage) {
      dialogImage.src = source.currentSrc || source.src;
    }

    opener = button;
    dialog.showModal();
    root.classList.add('has-dialog');
  }

  openButtons.forEach((button) => {
    button.addEventListener('click', () => openImage(button));
  });

  if (!supportsDialog) return;

  if (closeButton) {
    closeButton.addEventListener('click', () => dialog.close());
  }

  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });

  dialog.addEventListener('close', () => {
    root.classList.remove('has-dialog');
    if (opener) opener.focus();
  });
})();
