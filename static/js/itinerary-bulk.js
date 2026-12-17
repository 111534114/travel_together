(() => {
  // 每日行程：勾選多個項目一次刪除。按「選取刪除」後，點項目就是勾選；可以一鍵全選整趟或某一天。
  const form = document.getElementById('itemBulkForm');
  const start = document.getElementById('itemBulkStart');
  if (!form || !start) return;
  const panel = document.getElementById('itinerary');
  const all = document.getElementById('itemBulkAll');
  const count = document.getElementById('itemBulkCount');
  const submit = document.getElementById('itemBulkSubmit');
  const boxes = () => Array.from(panel.querySelectorAll('input.item-pick'));
  const dayBoxes = (group) => Array.from(group.querySelectorAll('input.item-pick'));
  const nameOf = (item) => {
    const input = item.querySelector('[name="title"]');
    return (input && input.value.trim()) || item.dataset.title || '行程項目';
  };

  const refresh = () => {
    const list = boxes();
    const picked = list.filter((box) => box.checked);
    list.forEach((box) => box.closest('.itinerary-item').classList.toggle('is-picked', box.checked));
    count.textContent = `已選 ${picked.length} 項`;
    submit.disabled = !picked.length;
    all.checked = list.length > 0 && picked.length === list.length;
    panel.querySelectorAll('.item-day-pick').forEach((button) => {
      const own = dayBoxes(button.group);
      button.textContent = own.length && own.every((box) => box.checked) ? '取消這天' : '全選這天';
    });
  };

  const addControls = () => {
    panel.querySelectorAll('.itinerary-item').forEach((item) => {
      const label = document.createElement('label');
      label.className = 'item-pick-label';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'item-pick';
      box.name = 'itinerary_ids';
      box.value = item.dataset.itineraryId;
      box.setAttribute('form', form.id);
      box.setAttribute('aria-label', `選取「${nameOf(item)}」`);
      label.appendChild(box);
      item.prepend(label);
    });
    panel.querySelectorAll('.itinerary-day-group').forEach((group) => {
      if (!group.querySelector('.itinerary-item')) return;
      const divider = group.previousElementSibling;
      const host = divider && divider.classList.contains('itinerary-day-divider') ? divider : group;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'smart-day-btn item-day-pick';
      button.group = group;
      button.addEventListener('click', () => {
        const own = dayBoxes(group);
        const next = !own.every((box) => box.checked);
        own.forEach((box) => { box.checked = next; });
        refresh();
      });
      host.appendChild(button);
    });
  };
  const setMode = (on) => {
    panel.querySelectorAll('.item-pick-label, .item-day-pick').forEach((node) => node.remove());
    if (on) addControls();
    else panel.querySelectorAll('.itinerary-item.is-picked').forEach((item) => item.classList.remove('is-picked'));
    panel.classList.toggle('item-bulk-mode', on);
    form.hidden = !on;
    start.hidden = on;
    refresh();
  };

  start.addEventListener('click', () => setMode(true));
  document.getElementById('itemBulkCancel').addEventListener('click', () => setMode(false));
  all.addEventListener('change', () => { boxes().forEach((box) => { box.checked = all.checked; }); refresh(); });
  panel.addEventListener('change', (event) => { if (event.target.classList.contains('item-pick')) refresh(); });
  // 勾選模式中點項目任何地方就是勾選；用 capture 擋掉項目上原本的按鈕和連結
  panel.addEventListener('click', (event) => {
    if (!panel.classList.contains('item-bulk-mode') || event.target.closest('.item-pick-label')) return;
    const item = event.target.closest('.itinerary-item');
    if (!item) return;
    event.preventDefault();
    event.stopPropagation();
    const box = item.querySelector('input.item-pick');
    if (box) { box.checked = !box.checked; refresh(); }
  }, true);
  form.addEventListener('submit', (event) => {
    const picked = boxes().filter((box) => box.checked);
    const names = picked.slice(0, 8).map((box) => `・${nameOf(box.closest('.itinerary-item'))}`).join('\n') + (picked.length > 8 ? '\n⋯' : '');
    if (!picked.length || !window.confirm(`確定要刪除這 ${picked.length} 個行程項目嗎？刪掉後無法復原。\n${names}`)) event.preventDefault();
  });
})();
