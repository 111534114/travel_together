(() => {
  // 行程項目：改「交通方式」時，自動依這個項目的距離重新估算「交通／移動時間(分鐘)」，使用者還是可以自己再改。
  // 距離的來源：前一站與這一站都有座標就用座標；沒有座標就用「原本的交通方式＋原本的分鐘數」反推距離。
  // 各交通方式的速度、固定耗時、繞路係數由伺服器(smart_trip.TRANSPORT_MODELS)提供，跟後端用同一份。
  const source = document.getElementById('transportModels');
  if (!source) return;
  let models = [];
  try { models = JSON.parse(source.textContent); } catch (error) { return; }

  const spoken = (minutes) => (minutes <= 60 ? `${minutes} 分鐘`
    : `${Math.floor(minutes / 60)} 小時${minutes % 60 ? ` ${minutes % 60} 分鐘` : ''}`);
  const match = (text) => {
    const t = (text || '').trim().toLowerCase();
    return t ? models.find((m) => m.keywords.some((k) => t.includes(k.toLowerCase()))) || null : null;
  };
  const minutesFor = (m, km) => Math.max(m.key === 'plane' ? m.overhead : 3, Math.round(m.overhead + km * m.road / m.speed * 60));
  const kmFromMinutes = (m, minutes) => Math.max(0, (minutes - m.overhead) * m.speed / 60 / m.road);
  const haversine = (a, b) => {
    const rad = (d) => d * Math.PI / 180;
    const arc = Math.sin(rad(b[0] - a[0]) / 2) ** 2 + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(rad(b[1] - a[1]) / 2) ** 2;
    return 6371.0088 * 2 * Math.asin(Math.min(1, Math.sqrt(arc)));
  };
  const point = (lat, lng) => {
    const a = parseFloat(lat), b = parseFloat(lng);
    return Number.isFinite(a) && Number.isFinite(b) && !(a === 0 && b === 0) ? [a, b] : null;
  };

  // ---- 沒有座標的項目：跟行程地圖用同一招，用名稱／地址向 Google 地點搜尋找位置(結果快取在這台瀏覽器，跟地圖共用) ----
  const FIND_KEY = 'itineraryPlaceLoc:', FIND_DAYS = 30;
  const cachedPlace = (query) => {
    try {
      const hit = JSON.parse(localStorage.getItem(FIND_KEY + query) || 'null');
      return hit && Date.now() - hit.at < FIND_DAYS * 864e5 ? hit : null;
    } catch (error) { return null; }
  };
  const rememberPlace = (query, loc) => {
    try { localStorage.setItem(FIND_KEY + query, JSON.stringify({ at: Date.now(), lat: loc && loc.lat, lng: loc && loc.lng, none: !loc })); } catch (error) { /* 存不起來就下次再查 */ }
  };
  let mapsLoading = null;
  const loadGoogle = () => {
    if (window.google && window.google.maps && window.google.maps.importLibrary) return Promise.resolve();
    if (mapsLoading) return mapsLoading;
    const mapEl = document.getElementById('itineraryMap');
    const key = mapEl && mapEl.dataset.googleKey;
    if (!key) return Promise.reject(new Error('沒有設定 Google 地圖金鑰'));
    mapsLoading = new Promise((resolve, reject) => {
      const started = Date.now();
      const wait = () => {
        if (window.google && window.google.maps && window.google.maps.importLibrary) resolve();
        else if (Date.now() - started > 10000) reject(new Error('Google 地圖載入逾時'));
        else setTimeout(wait, 150);
      };
      if (!document.querySelector('script[src*="maps.googleapis.com/maps/api/js"]')) {
        const script = document.createElement('script');
        script.src = 'https://maps.googleapis.com/maps/api/js?key=' + encodeURIComponent(key) + '&language=zh-TW&region=TW&loading=async';
        script.async = true;
        script.onerror = () => reject(new Error('Google 地圖載入失敗'));
        document.head.appendChild(script);
      }
      wait();
    });
    return mapsLoading;
  };
  const findPlace = (query) => {
    const hit = cachedPlace(query);
    if (hit) return Promise.resolve(hit.none ? null : [hit.lat, hit.lng]);
    return loadGoogle()
      .then(() => window.google.maps.importLibrary('places'))
      .then((lib) => lib.Place.searchByText({ textQuery: query, fields: ['location'], maxResultCount: 1, language: 'zh-TW', region: 'tw' }))
      .then((res) => {
        const place = res.places && res.places[0];
        const loc = place && place.location ? { lat: place.location.lat(), lng: place.location.lng() } : null;
        rememberPlace(query, loc);
        return loc ? [loc.lat, loc.lng] : null;
      });
  };
  const positionOf = (item) => {
    const own = point(item.dataset.lat, item.dataset.lng);
    if (own) return Promise.resolve(own);
    const form = item.querySelector('form [name="address"]');
    const query = item.dataset.find
      || [item.querySelector('form [name="title"]'), form].map((el) => (el ? el.value.trim() : '')).filter(Boolean).join(' ').slice(0, 200);
    return query ? findPlace(query) : Promise.resolve(null);
  };
  // 這個項目與行程順序中「上一站」之間的直線距離(公里)；算不出來會回傳說明原因的錯誤
  const resolveDistance = (form) => {
    const item = form.closest('.itinerary-item');
    const all = Array.from(document.querySelectorAll('.itinerary-item'));
    const previous = item ? all[all.indexOf(item) - 1] : null;
    if (!previous) return Promise.reject(new Error('這是行程的第一站，沒有上一站可以算距離'));
    return Promise.all([positionOf(previous), positionOf(item)]).then(([a, b]) => {
      if (!a || !b) throw new Error('Google 地圖找不到這一站或上一站的位置');
      return haversine(a, b);
    });
  };

  // 項目名稱開頭是「開車前往○○」「搭公車到○○」這種交通方式時，換交通方式就把名稱的開頭一起換掉
  const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const keywordPattern = models.flatMap((m) => m.keywords).sort((a, b) => b.length - a.length).map(escape).join('|');
  const titlePattern = new RegExp('^(?:搭乘|搭|乘坐|坐|騎|改搭|改騎|改)?(?:' + keywordPattern + ')(?=前往|到|至|往|去|抵達|回)', 'i');
  const retitle = (titleInput, model) => {
    if (!titleInput || !model.verb) return false;
    const match = titleInput.value.trim().match(titlePattern);
    if (!match) return false;
    const next = model.verb + titleInput.value.trim().slice(match[0].length);
    if (next === titleInput.value) return false;
    titleInput.value = next;
    titleInput.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  };

  document.querySelectorAll('.transport-method-estimate').forEach((input) => {
    const form = input.closest('form');
    const minutesInput = form && form.querySelector('[name="transport_minutes"]');
    const titleInput = form && form.querySelector('[name="title"]');
    if (!minutesInput) return;
    const prev = point(input.dataset.prevLat, input.dataset.prevLng);
    const here = point(input.dataset.itemLat, input.dataset.itemLng);
    let km = prev && here ? haversine(prev, here) : null;
    if (km === null) {
      const original = match(input.value), minutes = Number(minutesInput.value);
      if (original && minutes > 0) km = kmFromMinutes(original, minutes);
    }
    const hint = document.createElement('small');
    hint.className = 'transport-estimate-hint';
    minutesInput.closest('label').appendChild(hint);
    const editing = input.hasAttribute('data-prev-lat');  // 編輯既有項目才有「上一站」可以算
    let lookup = null, lookupError = '';
    let renameWanted = false;  // 使用者自己改交通方式時才順便改項目名稱；自動估算(打開表單)不動名稱
    const apply = () => {
      const model = match(input.value);
      if (!model) { hint.textContent = ''; return; }
      const renamed = renameWanted && retitle(titleInput, model);
      const notes = [];
      if (km === null) {
        if (editing && !lookup) {
          // 沒有座標、原本的分鐘數也是 0：去 Google 查上一站和這一站的位置，查到再回頭套用
          lookup = resolveDistance(form).then((distance) => { km = distance; apply(); })
            .catch((error) => { lookupError = error.message || '查詢地點失敗'; apply(); });
          notes.push('正在查詢兩站的位置⋯⋯');
        } else if (editing && lookupError) {
          notes.push(`沒辦法自動估算「${model.label}」要幾分鐘：${lookupError}，請自己填`);
        } else if (editing) {
          notes.push('正在查詢兩站的位置⋯⋯');
        }
      } else {
        const minutes = minutesFor(model, km);
        minutesInput.value = String(minutes);
        minutesInput.dispatchEvent(new Event('input', { bubbles: true }));
        notes.push(`依「${model.label}」估算：約 ${km < 1 ? Math.round(km * 1000) + ' 公尺' : km.toFixed(1) + ' 公里'}、${spoken(minutes)}，可自行修改`);
      }
      if (renamed) notes.push(`項目名稱已改成「${titleInput.value}」`);
      hint.textContent = notes.join('；');
    };
    const onUserChange = () => { renameWanted = true; apply(); };
    input.addEventListener('input', onUserChange);
    input.addEventListener('change', onUserChange);

    // 打開編輯表單時：分鐘數還是 0(沒填過)、交通方式認得，就主動估算，不用使用者先改一次交通方式。
    // 用「表單出現在畫面上」來判斷打開了，所以一進頁面不會對每個項目都去查地點(省額度)。
    if (editing && !(Number(minutesInput.value) > 0) && match(input.value)) {
      const run = () => { if (!(Number(minutesInput.value) > 0)) apply(); };
      if ('IntersectionObserver' in window) {
        const watcher = new IntersectionObserver((entries) => {
          if (!entries.some((entry) => entry.isIntersecting)) return;
          watcher.disconnect();
          run();
        });
        watcher.observe(minutesInput.closest('label'));  // 原本的分鐘欄位被藏起來了，要看整個欄位有沒有出現
      } else {
        form.addEventListener('focusin', run, { once: true });
      }
    }
  });
})();
