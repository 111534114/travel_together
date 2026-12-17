(() => {
    const byId = id => document.getElementById(id);
    const grid = byId('nearbyGrid');
    const more = byId('nearbyMore');
    const original = [...grid.children];
    const empty = byId('nearbyEmpty');
    const locate = byId('locateNearby');
    const reset = byId('resetNearby');
    const radius = byId('nearbyRadius');
    const kind = byId('nearbyKind');
    const external = byId('includeOsm');
    const status = byId('nearbyStatus');
    const hint = status.textContent;
    let active;

    function distance(a, b) {
        const rad = Math.PI / 180;
        const h = Math.sin((a.lat - b.lat) * rad / 2) ** 2
            + Math.cos(a.lat * rad) * Math.cos(b.lat * rad)
            * Math.sin((a.lon - b.lon) * rad / 2) ** 2;
        return 12742000 * Math.asin(Math.sqrt(Math.min(1, h)));
    }

    function category(value) {
        if (/咖啡|cafe/i.test(value)) return '咖啡廳';
        if (/公園|park/i.test(value)) return '公園';
        if (/美食|餐|小吃|甜點|restaurant|fast_food|food_court|ice_cream/i.test(value)) return '美食';
        return '景點';
    }

    function localPlace(card) {
        const {lat, lng, category: label} = card.dataset;
        const name = card.querySelector('h3').textContent;
        return {card, name, lat: parseFloat(lat), lon: parseFloat(lng), kind: category(label || name)};
    }

    function osmPlace(item) {
        const tags = item.tags || {};
        const point = item.center || item;
        const name = (tags['name:zh-Hant'] || tags['name:zh'] || tags.name || '').trim();
        const address = tags['addr:full'] || ['city','district','street','housenumber']
            .map(key => tags['addr:' + key] || '').join('');
        return {name, address, ref: item.type + '/' + item.id, lat: point.lat, lon: point.lon,
            kind: category(tags.amenity || tags.leisure || tags.tourism)};
    }

    function element(tag, className, text) {
        const el = document.createElement(tag);
        el.className = className;
        if (text) el.textContent = text;
        return el;
    }

    function osmCard(place) {
        const card = element('div', 'attraction-card-member');
        const link = element('a', 'attraction-card-link');
        link.href = 'https://www.openstreetmap.org/' + place.ref;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        const content = element('div', 'card-content');
        const label = element('strong', '');
        label.dataset.distance = '';
        content.append(element('p', '', 'OpenStreetMap · ' + place.kind),
            element('h3', '', place.name), label, element('p', '', place.address),
            element('span', '', '查看地圖 ↗'));
        link.append(content);
        const actions = element('div', 'attraction-card-actions');
        const button = element('button', 'member-btn outline small', '＋ 加入行程');
        button.type = 'button';
        Object.assign(button.dataset, {addToTrip: '', action: grid.dataset.action,
            name: place.name.slice(0, 150), address: place.address, osmRef: place.ref,
            lat: place.lat, lng: place.lon});
        actions.append(button);
        card.append(link, actions);
        return card;
    }

    function merge(search, places) {
        for (const place of places) {
            if (!place.name || !(Math.abs(place.lat) <= 90 && Math.abs(place.lon) <= 180)) continue;
            place.meters = distance(search.origin, place);
            if (place.meters > 3000) continue;
            const key = place.name.normalize('NFKC').toLowerCase().replace(/[\s·-]/g, '').replaceAll('臺', '台');
            const matches = search.names.get(key) || [];
            if (matches.some(other => distance(other, place) <= 100)) continue;
            matches.push(place);
            search.names.set(key, matches);
            search.places.push(place);
        }
        search.places.sort((a,b) => a.meters - b.meters);
        render();
    }

    function render() {
        if (!active?.origin) return;
        const visible = active.places.filter(p => p.meters <= Number(radius.value)
            && (!kind.value || p.kind === kind.value));
        more.hidden = visible.length <= active.limit;
        more.style.display = more.hidden ? 'none' : 'inline-flex';
        const cards = visible.slice(0, active.limit).map(p => {
            p.card ||= osmCard(p);
            const label = p.card.querySelector('[data-distance]');
            label.hidden = false;
            label.textContent = '直線距離約 ' + Math.round(p.meters) + ' 公尺';
            return p.card;
        });
        grid.replaceChildren(...cards);
        const osmCount = visible.filter(p => p.ref).length;
        status.textContent = active.message + (cards.length
            ? '找到 ' + visible.length + ' 個地點（平台 ' + (visible.length - osmCount) + ' 個・外部 ' + osmCount + ' 個），按直線距離排列。'
            : '此範圍暫無結果，請放大距離或切換分類。');
    }

    async function loadOsm(search) {
        const timer = setTimeout(() => search.controller.abort(), 36000);
        const messages = {
            timeout: '外部搜尋逾時',
            busy: '外部服務忙碌',
            invalid_response: '外部服務回傳異常',
            connection: '無法連線至外部服務'
        };
        try {
            const response = await fetch(grid.dataset.search, {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    lat: Number(search.origin.lat.toFixed(3)),
                    lon: Number(search.origin.lon.toFixed(3)),
                    radius: search.radius
                }),
                signal: search.controller.signal
            });
            const data = await response.json();
            if (active !== search) return;
            if (!response.ok || !Array.isArray(data.elements)) throw Error(data.error || 'invalid_response');
            search.message = '';
            merge(search, data.elements.map(osmPlace));
        } catch (error) {
            if (active !== search) return;
            const reason = search.controller.signal.aborted ? messages.timeout : messages[error.message];
            search.radius = 0;
            search.message = (reason || messages.connection) + (search.previous.length
                ? '，保留先前較小範圍的外部結果。' : '，僅顯示平台景點。');
            merge(search, search.previous);
        } finally {
            clearTimeout(timer);
            if (active === search) locate.disabled = false;
        }
    }

    function restore() {
        active?.controller.abort();
        active = null;
        more.hidden = true;
        more.style.display = 'none';
        for (const card of original) card.querySelector('[data-distance]').hidden = true;
        grid.replaceChildren(...original);
        if (empty) empty.hidden = false;
        locate.disabled = false;
        reset.disabled = true;
        status.textContent = hint;
    }

    locate.addEventListener('click', () => {
        restore();
        if (!window.isSecureContext || !navigator.geolocation) {
            status.textContent = '定位需要支援定位的瀏覽器及 HTTPS 或 localhost。也可以在上方手動選擇城市。';
            return;
        }
        const search = {controller: new AbortController()};
        active = search;
        locate.disabled = true;
        reset.disabled = false;
        status.textContent = '正在取得目前位置…';
        navigator.geolocation.getCurrentPosition(({coords}) => {
            if (active !== search) return;
            if (empty) empty.hidden = true;
            startSearch({lat: coords.latitude, lon: coords.longitude});
        }, error => {
            if (active !== search) return;
            restore();
            status.textContent = (error.code === 1 ? '未取得定位權限' : error.code === 3 ? '定位逾時' : '無法取得目前位置')
                + '，請重試或在上方手動選擇城市。';
        }, {timeout: 10000, enableHighAccuracy: true});
    });
    external?.addEventListener('change', restore);
    function startSearch(origin) {
        active.controller.abort();
        const previous = active.origin === origin
            ? (active.message && active.previous.length ? active.previous : active.places.filter(p => p.ref)) : [];
        const search = {origin, previous, limit: 48, radius: Number(radius.value), controller: new AbortController(),
            names: new Map(), places: [], message: ''};
        active = search;
        if (external?.checked) search.message = '正在搜尋 OpenStreetMap… ';
        merge(search, original.map(localPlace));
        locate.disabled = !!external?.checked;
        if (external?.checked) loadOsm(search);
    }

    more.addEventListener('click', () => {
        active.limit += 48;
        render();
    });
    radius.addEventListener('change', () => {
        if (!active?.origin) return;
        if (external?.checked && Number(radius.value) > active.radius) startSearch(active.origin);
        else render();
    });
    kind.addEventListener('change', render);
    reset.addEventListener('click', restore);
})();
