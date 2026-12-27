/* Bharat YatraSafe - connects the page's forms to the backend (/api/...).
   Loaded with <script src="/backend.js"></script> just before </body>. */
(function () {
  var TOKEN_KEY = 'yatraToken', USER_KEY = 'yatraUser';

  function getToken() { try { return localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; } }
  function getUser() { try { return JSON.parse(localStorage.getItem(USER_KEY) || 'null'); } catch (e) { return null; } }
  function clearSession() { try { localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(USER_KEY); } catch (e) {} }
  function el(id) { return document.getElementById(id); }
  function val(id) { var x = el(id); return x ? x.value : ''; }

  async function api(path, method, payload) {
    var headers = { 'Content-Type': 'application/json' };
    var t = getToken();
    if (t) headers['Authorization'] = 'Bearer ' + t;
    var res = await fetch('/api' + path, {
      method: method || 'GET',
      headers: headers,
      body: payload ? JSON.stringify(payload) : undefined
    });
    var data = {};
    try { data = await res.json(); } catch (e) {}
    if (!res.ok) throw new Error(data.error || ('Request failed (' + res.status + ')'));
    return data;
  }

  var GUIDE_FIELDS = {
    guideFullName: 'name', guideAge: 'age', guideEmail: 'email', guidePhone: 'phone',
    guideLanguages: 'languages', guideAbout: 'about', guideEducation: 'education',
    guideExperience: 'experience', guideRatingInput: 'rating', guideAuthority: 'authority',
    guideLicenseInput: 'license', guideExpertise: 'expertise'
  };

  async function loadGuideProfile() {
    try {
      var d = (await api('/guide-profile')).profile;
      if (!d) return;
      Object.keys(GUIDE_FIELDS).forEach(function (id) {
        var node = el(id);
        if (node && d[GUIDE_FIELDS[id]] != null) { try { node.value = d[GUIDE_FIELDS[id]]; } catch (e) {} }
      });
    } catch (e) {}
  }

  /* ---------- form submits (capture phase, so we run before the page's old demo handlers) ---------- */
  document.addEventListener('submit', async function (e) {
    var f = e.target;
    if (!f || !f.id) return;

    /* Registration (traveller + guide) */
    if (f.id === 'personalRegisterForm' || f.id === 'guideRegisterForm') {
      e.preventDefault(); e.stopImmediatePropagation();
      var isGuide = f.id === 'guideRegisterForm';
      var v = Array.prototype.slice.call(f.querySelectorAll('input:not([type=file]),textarea'))
        .map(function (x) { return x.value.trim(); });
      var msg = el('registerMsg');
      msg.textContent = 'Creating your account…';
      try {
        await api('/register', 'POST', {
          role: isGuide ? 'Guide' : 'User',
          name: v[0], email: v[1], phone: v[2], password: v[3],
          extra: isGuide ? { location: v[4], languages: v[5], about: v[6] } : { interests: v[4] }
        });
        msg.textContent = 'Account created successfully! You can now sign in.';
        f.reset();
        setTimeout(function () { if (window.showTab) showTab('login'); }, 900);
      } catch (err) { msg.textContent = err.message; }
      return;
    }

    /* Login */
    if (f.id === 'loginForm') {
      e.preventDefault(); e.stopImmediatePropagation();
      var role = val('loginRole'), email = val('email').trim(), password = val('password');
      var error = el('errorNote'), success = el('loginSuccess');
      error.classList.remove('visible'); success.classList.remove('visible');
      if (!email || !password) { error.textContent = 'Please enter both email and password before signing in.'; error.classList.add('visible'); return; }
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) { error.textContent = 'Please enter a valid email address, for example name@example.com.'; error.classList.add('visible'); return; }
      try {
        var d = await api('/login', 'POST', { role: role, email: email, password: password });
        localStorage.setItem(TOKEN_KEY, d.token);
        localStorage.setItem(USER_KEY, JSON.stringify(d.user));
        if (role === 'Guide') await loadGuideProfile();
        completeLogin(role, email);
      } catch (err) { error.textContent = err.message; error.classList.add('visible'); }
      return;
    }

    /* Review */
    if (f.id === 'reviewForm') {
      e.preventDefault(); e.stopImmediatePropagation();
      var text = f.querySelector('textarea').value.trim();
      var stars = Array.prototype.slice.call(document.querySelectorAll('#stars button.selected'))
        .map(function (b) { return +b.dataset.star; });
      var stars_n = stars.length ? Math.max.apply(null, stars) : 0;
      if (!stars_n) { alert('Please select a star rating first.'); return; }
      try {
        var u = getUser();
        await api('/reviews', 'POST', { rating: stars_n, text: text, name: u ? u.name : 'Traveller' });
        alert('Thank you! Your review has been saved.');
        f.reset();
        try { rating = 0; } catch (x) {}
        document.querySelectorAll('#stars button').forEach(function (b) { b.classList.remove('selected'); });
      } catch (err) { alert(err.message); }
      return;
    }

    /* Trip planner: keep the page's own itinerary builder running, and also save the request */
    if (f.id === 'tripForm') {
      try {
        var trip = {
          startCity: val('startCity'), destination: val('destination'),
          startDate: val('startDate'), endDate: val('endDate'),
          travelStyle: val('travelStyle'), budgetRange: val('budgetRange'),
          travellers: val('calcTravellers'), days: val('calcDays')
        };
        if (trip.destination.trim()) api('/trips', 'POST', trip).catch(function () {});
      } catch (x) {}
    }
  }, true);

  /* ---------- guide profile save button (page's own handler still runs too) ---------- */
  document.addEventListener('click', async function (e) {
    var btn = e.target.closest ? e.target.closest('#saveGuideProfile') : null;
    if (!btn) return;
    var msg = el('profileSaveMsg');
    var data = {};
    Object.keys(GUIDE_FIELDS).forEach(function (id) { data[GUIDE_FIELDS[id]] = val(id); });
    data.trips = Array.prototype.slice.call(document.querySelectorAll('.upcoming-trip')).map(function (r) {
      return {
        name: r.querySelector('.trip-name').value.trim(),
        from: r.querySelector('.trip-from').value,
        to: r.querySelector('.trip-to').value
      };
    }).filter(function (t) { return t.name || t.from || t.to; });
    try {
      await api('/guide-profile', 'POST', data);
      if (msg) msg.textContent = 'Guide profile saved.';
    } catch (err) { if (msg) msg.textContent = err.message; }
  }, true);

  /* ---------- suggestion box ---------- */
  window.sendSuggestion = async function () {
    var t = el('suggestion'), m = el('feedbackMsg'), text = t.value.trim();
    if (!text) { m.textContent = 'Please write a suggestion first.'; return; }
    try {
      var u = getUser();
      await api('/suggestions', 'POST', { text: text, name: u ? u.name : 'Traveller' });
      m.textContent = 'Thank you — your suggestion has been received.';
      t.value = '';
    } catch (err) { m.textContent = err.message; }
  };

  /* ---------- SOS: keep the page's share-location behaviour, and also record the alert ---------- */
  var originalSOS = window.shareSOSLocation;
  window.shareSOSLocation = function () {
    if (originalSOS) originalSOS.apply(this, arguments);
    if (!navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition(function (pos) {
      api('/sos', 'POST', { lat: pos.coords.latitude, lon: pos.coords.longitude }).catch(function () {});
    }, function () {}, { enableHighAccuracy: true, timeout: 10000 });
  };

  /* ---------- logout: also forget the saved sign-in ---------- */
  var originalLogout = window.logout;
  window.logout = function () {
    clearSession();
    if (originalLogout) return originalLogout.apply(this, arguments);
  };
})();
