(() => {
  // 「交通／移動時間」欄位拆成「小時」和「分鐘」兩格，比直接填 301 分鐘好讀。
  // 原本的 name="transport_minutes" 欄位留著(只是藏起來)，裡面永遠是「總分鐘數」，所以後端、其他程式都不用改。
  document.querySelectorAll('input[name="transport_minutes"]').forEach((input) => {
    if (input.dataset.durationReady) return;
    input.dataset.durationReady = '1';
    const proto = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
    const read = () => proto.get.call(input);

    const makeBox = (label) => {
      const box = document.createElement('input');
      box.type = 'number';
      box.min = '0';
      box.step = '1';
      box.inputMode = 'numeric';
      box.setAttribute('aria-label', label);
      return box;
    };
    const hours = makeBox('交通時間：小時');
    const minutes = makeBox('交通時間：分鐘');
    const wrap = document.createElement('span');
    wrap.className = 'duration-boxes';
    wrap.append(hours, '小時', minutes, '分鐘');
    input.hidden = true;
    input.after(wrap);

    const show = () => {
      const raw = read();
      const total = Math.max(0, parseInt(raw, 10) || 0);
      hours.value = raw === '' ? '' : String(Math.floor(total / 60));
      minutes.value = raw === '' ? '' : String(total % 60);
    };
    const write = () => {
      const empty = hours.value === '' && minutes.value === '';
      proto.set.call(input, empty ? '' : String((parseInt(hours.value, 10) || 0) * 60 + (parseInt(minutes.value, 10) || 0)));
    };
    // 其他程式(自動估算、彈窗)直接改 input.value 時，兩格跟著更新
    Object.defineProperty(input, 'value', { configurable: true, get: read, set(value) { proto.set.call(input, value); show(); } });
    [hours, minutes].forEach((box) => {
      box.addEventListener('input', write);
      box.addEventListener('change', () => { write(); show(); });  // 例如分鐘填 90，離開欄位時整理成 1 小時 30 分
    });
    input.addEventListener('input', show);
    if (input.form) input.form.addEventListener('reset', () => setTimeout(show, 0));
    show();
  });
})();
