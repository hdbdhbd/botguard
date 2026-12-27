// تحويل الأوقات إلى توقيت جهاز المستخدم
document.querySelectorAll('time[data-ts]').forEach(function (el) {
  var d = new Date(parseFloat(el.dataset.ts) * 1000);
  try {
    el.textContent = d.toLocaleString('ar', { dateStyle: 'medium', timeStyle: 'short' });
  } catch (e) {
    el.textContent = d.toLocaleString();
  }
  el.title = d.toISOString();
});

// تأكيد الإجراءات الحساسة والإرسال التلقائي للفلاتر
document.addEventListener('submit', function (e) {
  var m = e.target.getAttribute && e.target.getAttribute('data-confirm');
  if (m && !window.confirm(m)) e.preventDefault();
});
document.addEventListener('change', function (e) {
  if (e.target.hasAttribute && e.target.hasAttribute('data-autosubmit') && e.target.form) e.target.form.submit();
});

// ── عربي / English (الدفعة الأولى: القائمة، رأس السيرفر، صفحة الاسترجاع) ──
(function () {
  var lang = 'ar';
  try { lang = localStorage.getItem('lang') || 'ar'; } catch (e) {}

  var box = document.querySelector('.nav-end');
  if (box) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn btn-ghost btn-sm';
    btn.textContent = lang === 'en' ? 'العربية' : 'English';
    btn.onclick = function () {
      try { localStorage.setItem('lang', lang === 'en' ? 'ar' : 'en'); } catch (e) {}
      location.reload();
    };
    box.prepend(btn);
  }
  if (lang !== 'en') return;

  var words = {
    'السيرفرات': 'Servers', '🛠️ المطورين': '🛠️ Developers', 'خروج': 'Log out',
    'تسجيل الدخول بديسكورد': 'Log in with Discord', '📊 نظرة عامة': '📊 Overview', '📜 السجل': '📜 Activity',
    '♻️ الاسترجاع': '♻️ Restore', '⚙️ الإعدادات': '⚙️ Settings', '🆘 المساعدة': '🆘 Support', '👑 بريميوم': '👑 Premium',
    'اكتب اسم السيرفر مثل ما هو عشان يبدأ الاسترجاع.': 'Type the server name exactly to start the restore.',
    'البوت يحتاج صلاحية Manage Channels و Manage Roles.': 'The bot needs Manage Channels and Manage Roles.',
    'وش بيرجع': 'What will be restored', 'للتأكيد اكتب:': 'To confirm, type:', 'استرجع الآن': 'Restore now',
    'اللقطات': 'Snapshots', 'خذ لقطة الآن': 'Take a snapshot now', 'استرجاع': 'Restore',
    'ما فيه لقطات للحين. خذ أول لقطة.': 'No snapshots yet. Take your first one.'
  };
  var rules = [
    [/^🛡️ (.*) · حماية سيرفرك أولاً · الأوقات تظهر بتوقيت جهازك$/, '🛡️ $1 · Your server’s protection first · Times are in your device’s time zone'],
    [/^(\d+) عضو · ينتهي الاشتراك بعد (\d+) يوم$/, '$1 members · Subscription ends in $2 days'],
    [/^(\d+) عضو$/, '$1 members'],
    [/^\((يدوية|تلقائية)\): (\d+) روم، (\d+) رتبة$/, function (m, k, c, r) {
      return '(' + (k === 'يدوية' ? 'manual' : 'automatic') + '): ' + c + ' channels, ' + r + ' roles';
    }],
    [/^(جاري|انتهى) الاسترجاع: (\d+) من (\d+)$/, function (m, s, a, b) {
      return (s === 'جاري' ? 'Restoring' : 'Restore finished') + ': ' + a + ' of ' + b;
    }],
    [/^الرتب \((\d+)\): (.*)$/, function (m, n, l) { return 'Roles (' + n + '): ' + (l === 'ولا شي' ? 'none' : l); }],
    [/^الأقسام والرومات \((\d+)\): (.*)$/, function (m, n, l) { return 'Categories and channels (' + n + '): ' + (l === 'ولا شي' ? 'none' : l); }],
    [/^⚠️ رتبة (.*): رجعت بصلاحيات ناقصة \(البوت ما يملكها\)$/, '⚠️ Role $1: restored with fewer permissions (the bot lacks them)'],
    [/^⚠️ ما قدرت أعطي (.*) رتبة (.*)$/, '⚠️ Could not give $1 the role $2'],
    [/^⚠️ #(.*): رجع مخفي، اضبط صلاحياته يدوياً$/, '⚠️ #$1: restored as hidden, set its permissions manually'],
    [/^⚠️ رتبة (.*)$/, '⚠️ Role $1'],
    [/^⚠️ توقف الاسترجاع: (.*)$/, '⚠️ Restore stopped: $1']
  ];

  document.documentElement.lang = 'en';
  document.documentElement.dir = 'ltr';
  var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), node;
  while ((node = walker.nextNode())) {
    if (/^(SCRIPT|STYLE|TEXTAREA)$/.test(node.parentNode.nodeName)) continue;
    var text = node.nodeValue.replace(/\s+/g, ' ').trim();
    var out = Object.prototype.hasOwnProperty.call(words, text) ? words[text] : null;
    for (var i = 0; out === null && i < rules.length; i++) {
      if (rules[i][0].test(text)) out = text.replace(rules[i][0], rules[i][1]);
    }
    if (out !== null) node.nodeValue = node.nodeValue.match(/^\s*/)[0] + out + node.nodeValue.match(/\s*$/)[0];
  }
  document.querySelectorAll('time[data-ts]').forEach(function (el) {
    el.textContent = new Date(parseFloat(el.dataset.ts) * 1000).toLocaleString('en', { dateStyle: 'medium', timeStyle: 'short' });
  });
})();
