(() => {
  // 「我的旅程」勾選多趟行程一次刪除：按「選取刪除」進入勾選模式，點卡片就是勾選(不會跳進行程)
  const form = document.getElementById('bulkDeleteForm');
  const grid = document.getElementById('memberTripGrid');
  const start = document.getElementById('bulkStart');
  if (!form || !grid || !start) return;
  const all = document.getElementById('bulkAll');
  const count = document.getElementById('bulkCount');
  const submit = document.getElementById('bulkSubmit');
  const boxes = () => Array.from(grid.querySelectorAll('input[name="trip_ids"]'));
  const shown = (box) => { const card = box.closest('.trip-card-member'); return !card.hidden && card.style.display !== 'none'; };

  const refresh = () => {
    const picked = boxes().filter((box) => box.checked);
    boxes().forEach((box) => box.closest('.trip-card-member').classList.toggle('is-picked', box.checked));
    count.textContent = `已選 ${picked.length} 趟`;
    submit.disabled = !picked.length;
    const visible = boxes().filter(shown);
    all.checked = visible.length > 0 && visible.every((box) => box.checked);
  };
  const setMode = (on) => {
    grid.classList.toggle('bulk-mode', on);
    form.hidden = !on;
    start.hidden = on;
    if (!on) boxes().forEach((box) => { box.checked = false; });
    refresh();
  };

  start.addEventListener('click', () => setMode(true));
  document.getElementById('bulkCancel').addEventListener('click', () => setMode(false));
  all.addEventListener('change', () => { boxes().filter(shown).forEach((box) => { box.checked = all.checked; }); refresh(); });
  grid.addEventListener('change', (event) => { if (event.target.name === 'trip_ids') refresh(); });
  // 勾選模式中，點卡片任何地方都是勾選／取消；用 capture 擋掉原本「點卡片進入行程」和卡片上的按鈕
  grid.addEventListener('click', (event) => {
    if (!grid.classList.contains('bulk-mode') || event.target.closest('.bulk-check')) return;
    const card = event.target.closest('.trip-card-member');
    if (!card) return;
    event.preventDefault();
    event.stopPropagation();
    const box = card.querySelector('input[name="trip_ids"]');
    if (box) { box.checked = !box.checked; refresh(); }
  }, true);
  form.addEventListener('submit', (event) => {
    const picked = boxes().filter((box) => box.checked);
    const names = picked.slice(0, 5).map((box) => `「${box.dataset.name}」`).join('、') + (picked.length > 5 ? '⋯' : '');
    if (!picked.length || !window.confirm(`確定要刪除這 ${picked.length} 趟行程嗎？\n${names}\n30 天內可以在「最近刪除」復原。`)) event.preventDefault();
  });
})();
