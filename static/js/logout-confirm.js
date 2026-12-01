(() => {
  // 按「登出」先問一次「確定要登出嗎？」，避免手滑；站內所有指向 /logout 的連結都適用(會員、後台)
  let overlay = null;

  function close() {
    if (overlay) overlay.remove();
    overlay = null;
    document.removeEventListener('keydown', onKey);
  }
  function onKey(event) { if (event.key === 'Escape') close(); }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function ask(href) {
    close();
    overlay = el('div', 'lc-overlay');
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-labelledby', 'lcTitle');
    const box = el('div', 'lc-box');
    const title = el('h2', 'lc-title', '確定要登出嗎？'); title.id = 'lcTitle';
    const text = el('p', 'lc-text', '登出後需要重新登入，才能使用會員功能。');
    const actions = el('div', 'lc-actions');
    const cancel = el('button', 'lc-btn', '取消'); cancel.type = 'button'; cancel.addEventListener('click', close);
    const ok = el('a', 'lc-btn lc-danger', '確定登出'); ok.href = href;
    actions.append(cancel, ok);
    box.append(title, text, actions);
    overlay.appendChild(box);
    overlay.addEventListener('mousedown', (event) => { if (event.target === overlay) close(); });
    document.body.appendChild(overlay);
    document.addEventListener('keydown', onKey);
    cancel.focus();
  }

  document.addEventListener('click', (event) => {
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!link || link.classList.contains('lc-btn')) return;
    let url;
    try { url = new URL(link.href, location.href); } catch (error) { return; }
    if (url.origin !== location.origin || url.pathname !== '/logout') return;
    event.preventDefault();
    ask(link.href);
  });

  // 登出後按瀏覽器的「上一頁」：瀏覽器有時會直接從記憶體拿出登入時的舊畫面(不會重新跟網站要)，
  // 這時強制重新載入，網站發現已經登出，就會把人帶回登入頁，不會讓人看到或操作登入時的畫面。
  window.addEventListener('pageshow', (event) => { if (event.persisted) location.reload(); });
})();
