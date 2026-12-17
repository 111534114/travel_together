// 行程記帳：右下角「＋」記一筆、「AI+」拍收據自動填好；點一筆帳可以看分攤、修改、刪除；「💰 結餘」看誰該給誰多少。
(function () {
    var root = document.querySelector('[data-ledger]');
    if (!root) return;

    var me = Number(root.dataset.me);
    var tripCurrency = root.dataset.tripCurrency;
    var zeroDecimalCurrencies = (root.dataset.zeroDecimal || '').split(',').filter(Boolean);
    var rates = {};
    try { rates = JSON.parse(root.dataset.rates || '{}'); } catch (e) { rates = {}; }
    var saveUrl = root.dataset.saveUrl;
    var deleteUrl = root.dataset.deleteUrl;
    var scanUrl = root.dataset.scanUrl;
    var CURRENCY_KEY = 'ledgerCurrency:' + location.pathname;

    var dialog = root.querySelector('[data-ledger-dialog]');
    var form = dialog.querySelector('[data-ledger-form]');
    var deleteForm = dialog.querySelector('[data-ledger-delete-form]');
    document.body.appendChild(dialog);  // 記帳分頁藏起來時，視窗也要能正常打開

    var fabs = root.querySelector('[data-ledger-fabs]');
    var aiInput = root.querySelector('[data-ledger-ai]');
    var amountInput = form.querySelector('[data-ledger-amount]');
    var currencySelect = form.querySelector('[data-ledger-currency]');
    var convertEl = form.querySelector('[data-ledger-convert]');
    var splitPreview = form.querySelector('[data-ledger-split-preview]');
    var payerSelect = form.querySelector('[data-ledger-payer]');
    var receiptInput = form.querySelector('[data-ledger-receipt]');
    var receiptNow = form.querySelector('[data-ledger-receipt-now]');
    var detailEl = form.querySelector('[data-ledger-detail]');
    var aiResult = form.querySelector('[data-ledger-ai-result]');
    var deleteBtn = form.querySelector('[data-ledger-delete]');
    var submitBtn = form.querySelector('[data-ledger-submit]');
    var titleEl = form.querySelector('[data-ledger-title]');
    var splitBoxes = function () { return Array.prototype.slice.call(form.querySelectorAll('input[name="split_user_ids"]')); };
    var editingId = null;

    function money(value) {
        var n = Math.round(Number(value) * 100) / 100;
        return n.toLocaleString('zh-TW', { maximumFractionDigits: 2 });
    }
    // 行程幣別沒有小數(例如台幣)：換算和每人分攤都無條件進位到整數，跟存檔後的金額一樣
    var tripWhole = zeroDecimalCurrencies.indexOf(tripCurrency) !== -1;
    function tripMoney(value) {
        return tripWhole ? Math.ceil(Number(value) - 1e-9).toLocaleString('zh-TW') : money(value);
    }
    function el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }
    // 換成行程幣別(網頁上的即時預估；真的存檔時後端會用最新匯率再算一次)
    function toTrip(amount, code) {
        if (code === tripCurrency) return amount;
        if (!rates[code] || !rates[tripCurrency]) return null;
        return amount / rates[code] * rates[tripCurrency];
    }

    function applyAmountStep() {
        var isZeroDecimal = zeroDecimalCurrencies.indexOf(currencySelect.value) !== -1;
        amountInput.step = isZeroDecimal ? '1' : '0.01';
        amountInput.min = isZeroDecimal ? '1' : '0.01';
        if (isZeroDecimal && amountInput.value && amountInput.value.indexOf('.') !== -1) {
            amountInput.value = String(Math.round(parseFloat(amountInput.value)) || '');
        }
    }

    function refreshHints() {
        applyAmountStep();
        var amount = parseFloat(amountInput.value) || 0;
        var code = currencySelect.value;
        var converted = toTrip(amount, code);
        convertEl.textContent = code !== tripCurrency && amount
            ? (converted == null ? '查不到這個幣別的匯率' : '約 ' + tripCurrency + ' ' + tripMoney(converted) + '（依目前匯率估算）') : '';
        var count = splitBoxes().filter(function (box) { return box.checked; }).length;
        splitPreview.textContent = count && amount && converted != null
            ? (count === 1 ? '・個人支出 ' : '・' + count + ' 人平分，每人約 ') + tripCurrency + ' ' + tripMoney(converted / count) : '';
    }
    [amountInput, currencySelect].forEach(function (input) { input.addEventListener('input', refreshHints); });
    form.addEventListener('change', function (e) { if (e.target.name === 'split_user_ids' || e.target === currencySelect) refreshHints(); });

    form.querySelector('[data-ledger-split-all]').addEventListener('click', function () {
        splitBoxes().forEach(function (box) { box.checked = true; }); refreshHints();
    });
    form.querySelector('[data-ledger-split-payer]').addEventListener('click', function () {
        splitBoxes().forEach(function (box) { box.checked = box.value === payerSelect.value; }); refreshHints();
    });

    function setEditable(on) {
        Array.prototype.forEach.call(form.elements, function (field) {
            if (field.type === 'button' && field.hasAttribute('data-ledger-close')) return;
            field.disabled = !on;
        });
        submitBtn.hidden = !on;
    }

    function open() {
        if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open', '');
        setTimeout(function () { amountInput.focus(); }, 30);
    }
    function close() {
        if (typeof dialog.close === 'function') dialog.close(); else dialog.removeAttribute('open');
    }
    dialog.querySelectorAll('[data-ledger-close]').forEach(function (btn) { btn.addEventListener('click', close); });
    dialog.addEventListener('click', function (e) { if (e.target === dialog) close(); });  // 點視窗外面關掉

    // ---------- 日期只能選行程期間 ----------
    // 日期欄的 min／max 是行程的第一天和最後一天；修改舊帳時，如果那筆原本就在期間外（行程改過日期），
    // 暫時放寬到包含它，不然瀏覽器會擋住整筆無法儲存（伺服器也允許日期沒改的舊帳）。
    var dateInput = form.elements.expense_date;
    var tripMin = dateInput.min, tripMax = dateInput.max;
    function setDateBounds(keepDate) {
        dateInput.min = keepDate && tripMin && keepDate < tripMin ? keepDate : tripMin;
        dateInput.max = keepDate && tripMax && keepDate > tripMax ? keepDate : tripMax;
    }
    function inTrip(day) { return (!tripMin || day >= tripMin) && (!tripMax || day <= tripMax); }

    // ---------- 記一筆 ----------
    function openNew() {
        editingId = null;
        form.reset();
        form.action = saveUrl;
        titleEl.textContent = '記一筆';
        var saved = null;
        try { saved = localStorage.getItem(CURRENCY_KEY); } catch (e) {}
        currencySelect.value = saved && currencySelect.querySelector('option[value="' + saved + '"]') ? saved : tripCurrency;
        setDateBounds(null);
        form.elements.expense_date.value = root.dataset.defaultDate;
        payerSelect.value = String(me);
        splitBoxes().forEach(function (box) { box.checked = true; });
        var firstCat = form.querySelector('input[name="category_id"]');
        if (firstCat) firstCat.checked = true;
        deleteBtn.hidden = true;
        detailEl.hidden = true; detailEl.textContent = '';
        receiptNow.hidden = true; receiptNow.textContent = '';
        aiResult.textContent = '';
        setEditable(true);
        refreshHints();
        open();
    }
    // 「＋ 記一筆」：面板裡、空白提示裡、右下角浮動按鈕都有
    root.querySelectorAll('[data-ledger-add]').forEach(function (btn) { btn.addEventListener('click', openNew); });
    root.querySelectorAll('[data-ledger-ai-pick]').forEach(function (btn) { btn.addEventListener('click', function () { aiInput.click(); }); });
    form.addEventListener('submit', function () {
        try { localStorage.setItem(CURRENCY_KEY, currencySelect.value); } catch (e) {}
        submitBtn.disabled = true; submitBtn.textContent = '儲存中…';
    });

    // ---------- 點一筆：看明細／修改 ----------
    root.querySelectorAll('[data-ledger-row]').forEach(function (row) {
        row.addEventListener('click', function () {
            var data;
            try { data = JSON.parse(row.dataset.ledgerRow); } catch (e) { return; }
            editingId = data.id;
            form.reset();
            form.action = saveUrl + '/' + data.id;
            titleEl.textContent = data.can_edit ? '修改這筆帳' : '這筆帳的明細';
            form.elements.expense_name.value = data.name;
            amountInput.value = data.amount;
            currencySelect.value = currencySelect.querySelector('option[value="' + data.currency + '"]') ? data.currency : tripCurrency;
            setDateBounds(data.date);
            form.elements.expense_date.value = data.date;
            payerSelect.value = String(data.payer_id);
            var cat = data.category_id && form.querySelector('input[name="category_id"][value="' + data.category_id + '"]');
            form.querySelectorAll('input[name="category_id"]').forEach(function (r) { r.checked = false; });
            if (cat) cat.checked = true;
            var ids = (data.split_ids || []).map(String);
            splitBoxes().forEach(function (box) { box.checked = !ids.length || ids.indexOf(box.value) !== -1; });
            form.elements.note.value = data.note || '';
            aiResult.textContent = '';
            // 收據
            receiptNow.textContent = '';
            receiptNow.hidden = !data.receipt_url;
            if (data.receipt_url) {
                receiptNow.appendChild(document.createTextNode('目前的收據：'));
                var link = el('a', '', '查看');
                link.href = data.receipt_url; link.target = '_blank'; link.rel = 'noopener';
                receiptNow.appendChild(link);
                receiptNow.appendChild(document.createTextNode('（重新上傳會換成新的）'));
            }
            // 分攤明細(誰已還、誰未還)
            detailEl.textContent = '';
            if (data.splits && data.splits.length) {
                detailEl.appendChild(el('b', '', '分攤明細（共 ' + data.trip_amount + '）'));
                var list = el('ul');
                data.splits.forEach(function (s) {
                    var li = el('li');
                    li.appendChild(el('span', '', s.name + (s.user_id === me ? '（你）' : '')));
                    li.appendChild(el('span', '', tripCurrency + ' ' + tripMoney(s.amount)));
                    var paid = s.status !== 'unpaid';
                    li.appendChild(el('em', paid ? 'paid' : 'unpaid', s.user_id === data.payer_id ? '付錢的人' : (paid ? '已還' : '未還')));
                    list.appendChild(li);
                });
                detailEl.appendChild(list);
                if (data.can_edit) detailEl.appendChild(el('small', '', '修改金額或分攤的人之後，這筆的「已還」會重新計算。'));
            }
            if (data.items) detailEl.appendChild(el('small', '', '這筆有 ' + data.items + ' 筆發票明細（舊版記帳留下的）。'));
            detailEl.hidden = !detailEl.childNodes.length;
            deleteBtn.hidden = !data.can_edit;
            setEditable(!!data.can_edit);
            refreshHints();
            open();
        });
    });

    deleteBtn.addEventListener('click', function () {
        if (!editingId || !confirm('確定要刪除「' + form.elements.expense_name.value + '」這筆帳嗎？分攤和已還紀錄也會一起刪掉。')) return;
        deleteForm.action = deleteUrl.replace('/0/delete', '/' + editingId + '/delete');
        deleteForm.submit();
    });

    // ---------- AI+：拍收據自動填 ----------
    var KIND_TO_CATEGORY = { flight: '交通', train: '交通', hotel: '住宿', ticket: '門票' };
    function pickCategory(name) {
        var label = Array.prototype.find.call(form.querySelectorAll('.ledger-cat'), function (l) { return l.textContent.indexOf(name) !== -1; });
        if (label) label.querySelector('input').checked = true;
    }
    aiInput.addEventListener('change', function () {
        var file = aiInput.files[0];
        if (!file) return;
        openNew();
        if (file.size > 8 * 1024 * 1024) { aiResult.innerHTML = '<p class="ledger-ai-error">圖片超過 8MB，請裁切或壓縮後再上傳。</p>'; aiInput.value = ''; return; }
        // 這張照片順便當收據存起來
        try { var dt = new DataTransfer(); dt.items.add(file); receiptInput.files = dt.files; } catch (e) {}
        aiResult.innerHTML = '<p class="ledger-ai-loading">AI 辨識中，大約 5–10 秒…</p>';
        var body = new FormData();
        body.append('image', file);
        fetch(scanUrl, { method: 'POST', body: body })
            .then(function (res) { return res.json().catch(function () { return {}; }).then(function (json) { if (!res.ok) throw new Error(json.error || '辨識失敗，請手動填寫。'); return json; }); })
            .then(function (data) {
                if (data.expense_name || data.merchant) form.elements.expense_name.value = data.expense_name || data.merchant;
                if (data.amount != null) amountInput.value = data.amount;
                if (data.currency && currencySelect.querySelector('option[value="' + String(data.currency).toUpperCase() + '"]')) currencySelect.value = String(data.currency).toUpperCase();
                var day = data.date || (data.itinerary && data.itinerary.date);
                if (day && inTrip(day)) form.elements.expense_date.value = day;  // 收據日期不在行程期間就不帶入
                var note = [data.merchant, data.details].filter(Boolean).join('｜');
                if (note) form.elements.note.value = note;
                pickCategory(KIND_TO_CATEGORY[data.kind] || (/餐|食|飲/.test(note + (data.expense_name || '')) ? '餐飲' : '其他'));
                aiResult.textContent = '';
                aiResult.appendChild(el('p', 'ledger-ai-ok', '✅ 已辨識為「' + (data.kind_label || '收據') + '」並填好，確認一下再按儲存。'));
                (data.warnings || []).forEach(function (w) { aiResult.appendChild(el('p', 'ledger-ai-warn', '⚠️ ' + w)); });
                refreshHints();
            })
            .catch(function (error) {
                aiResult.textContent = '';
                aiResult.appendChild(el('p', 'ledger-ai-error', error.message));
            })
            .then(function () { aiInput.value = ''; });
    });

    // ---------- 結餘 ----------
    var settleBox = root.querySelector('[data-ledger-settle]');
    var settleBtn = root.querySelector('[data-ledger-toggle-settle]');
    settleBtn.addEventListener('click', function () {
        settleBox.hidden = !settleBox.hidden;
        settleBtn.setAttribute('aria-expanded', settleBox.hidden ? 'false' : 'true');
        if (!settleBox.hidden) settleBox.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    });
    settleBox.querySelectorAll('form[data-confirm]').forEach(function (f) {
        f.addEventListener('submit', function (e) { if (!confirm(f.dataset.confirm)) e.preventDefault(); });
    });

    // ---------- 右下角按鈕只在「記帳」分頁出現 ----------
    function syncFabs() { fabs.hidden = root.hidden; }
    new MutationObserver(syncFabs).observe(root, { attributes: true, attributeFilter: ['hidden'] });
    syncFabs();
    document.body.appendChild(fabs);  // 固定在畫面右下角
})();
