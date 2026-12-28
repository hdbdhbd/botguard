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
    "استرجاع السيرفر:": "Server restore:",
    "لقطة تلقائية كل ساعة، وترجيع الرومات والرتب المحذوفة بضغطة": "an automatic snapshot every hour, and deleted channels and roles come back in one click",
    "حدود الخطر:": "Danger limits:",
    "تحدد كم روم أو رتبة تنحذف عشان البوت يعلن الخطر": "choose how many deleted channels or roles raise the alarm",
    "تنبيه فوري لصاحب السيرفر عند الحذف الجماعي": "Instant alert to the server owner on mass deletion",
    'حد إعلان الخطر': 'Danger limit', 'عدد الرومات المحذوفة': 'Deleted channels', 'عدد الرتب المحذوفة': 'Deleted roles', 'حفظ الحد': 'Save limit',
    'التنبيهات ما توصلني': 'I’m not getting alerts', 'البوت ما يطرد أو يحظر': 'The bot doesn’t kick or ban', 'ما فهمت إعداد معين': 'I don’t understand a setting',
    'حساسية فحص الحسابات المشبوهة': 'Suspicious account sensitivity', 'البوت يشتغل بشكل غلط': 'The bot is misbehaving', 'شي ثاني': 'Something else',
    'خطأ': 'Error', 'صار خطأ غير متوقع. جرّب مرة ثانية بعد شوي.': 'Something went wrong. Try again shortly.',
    "المساعدة ·": "Support ·",
    "اكتب عنواناً واضحاً (3 أحرف على الأقل) ووصفاً للمشكلة (10 أحرف على الأقل).": "Write a clear title (3+ characters) and a description of the problem (10+ characters).",
    "عندكم": "You have",
    "تذاكر مفتوحة. أغلق وحدة منها أول ثم افتح جديدة.": "open tickets. Close one before opening a new one.",
    "🆘 اطلب مساعدة من المطورين": "🆘 Ask the developers for help",
    "يوصل المطورين إشعار، ويستلم التذكرة أول مطوّر متاح ويكلمك هنا. البوت يرفق تلقائياً فحص صلاحياته في سيرفرك. المطوّر ما يعدّل أي إعداد إلا بموافقة": "Developers are notified and the first available one takes the ticket and talks to you here. The bot attaches its permission check automatically. A developer changes no setting without approval from",
    "مالك السيرفر": "the server owner",
    "وبمدة محددة.": "and only for a set time.",
    "نوع المشكلة": "Problem type",
    "العنوان": "Title",
    "وصف المشكلة": "Problem description",
    "إرسال الطلب": "Send request",
    "تذاكر السيرفر": "Server tickets",
    "ما فتحتوا أي تذكرة للحين.": "You haven’t opened any tickets yet.",
    "تذكرة #": "Ticket #",
    "تغيّرت حالة التذكرة.": "The ticket status changed.",
    "حدّث الصفحة": "Refresh the page",
    "إرسال": "Send",
    "التذكرة مغلقة.": "This ticket is closed.",
    "فتحها:": "Opened by:",
    "المطوّر:": "Developer:",
    "تاريخ الفتح:": "Opened on:",
    "الأعضاء:": "Members:",
    "· حالة البوت الحين:": "· Bot status now:",
    "إجراءات": "Actions",
    "مستلمة من": "Claimed by",
    "🔑 طلب إذن تعديل": "🔑 Edit access request",
    "المطوّر": "Developer",
    "يطلب تعديل إعدادات البوت في هذا السيرفر.": "is asking to edit the bot settings on this server.",
    "يقدر:": "Can:",
    "يغيّر إعدادات البوت (روم التنبيهات، الحساسية، الحجر...).": "Change bot settings (alerts channel, sensitivity, quarantine...).",
    "ما يقدر:": "Cannot:",
    "يغيّر من يملك صلاحية القرارات، أو البوتات الموثوقة، أو يشوف السجل والإحصائيات، أو يعطي نفسه أي صلاحية في ديسكورد. كل تعديل ينسجل ويوصلك.": "Change who can make decisions or the trusted bots, see the log and statistics, or give themselves any Discord permission. Every change is logged and sent to you.",
    "المدة": "Duration",
    "✅ موافقة": "✅ Approve",
    "⛔ رفض": "⛔ Reject",
    "القرار لصاحب التذكرة أو لمالك السيرفر.": "The ticket owner or the server owner decides.",
    "🔓 إذن التعديل ساري": "🔓 Edit access is active",
    "ينتهي": "ends",
    "لين تنتهي التذكرة": "until the ticket ends",
    "فتح إعدادات السيرفر": "Open server settings",
    "فحص البوت (وقت فتح التذكرة)": "Bot check (when the ticket was opened)",
    "🧾 تعديلات هذي التذكرة": "🧾 Changes made in this ticket",
    "الرئيسية": "Home",
    "🛡️ حماية متكاملة لسيرفرات ديسكورد": "🛡️ Complete protection for Discord servers",
    "احمِ سيرفرك من البوتات والحسابات الوهمية": "Protect your server from bots and fake accounts",
    "يراجع كل بوت يدخل سيرفرك، ويكشف الحسابات المشبوهة والهجمات الجماعية، ويعطيك القرار بضغطة زر. ومن لوحة التحكم تضبط كل شي وتتابع الإحصائيات.": "It reviews every bot that joins, detects suspicious accounts and raids, and gives you the decision in one click. Configure everything and follow statistics from the dashboard.",
    "افتح لوحة التحكم": "Open dashboard",
    "أضف البوت لسيرفرك": "Add the bot to your server",
    "مراجعة البوتات": "Bot review",
    "تنبيه فوري بكل بوت جديد مع صلاحياته ومن أضافه، وحجر تلقائي للصلاحيات الخطيرة لين تقرر.": "Instant alert for each new bot with its permissions and who added it, plus automatic quarantine of dangerous permissions until you decide.",
    "كشف الحسابات الوهمية": "Fake account detection",
    "نظام نقاط يفحص عمر الحساب والصورة والاسم، ويصنّف العضو: سليم، مشبوه، أو عالي الخطورة.": "A points system checks account age, avatar and name, and rates the member: safe, suspicious or high risk.",
    "كشف الهجمات": "Raid detection",
    "لو دخلت مجموعة حسابات مشبوهة بوقت قصير يجمعها البوت، وتطردها أو تحظرها كلها بضغطة.": "If a group of suspicious accounts joins quickly, the bot groups them so you can kick or ban them all in one click.",
    "إحصائيات واضحة": "Clear statistics",
    "كم دخل، كم انطرد وانحظر وانسمح له، ومن اتخذ كل قرار، مع رسم بياني للأيام الأخيرة.": "Who joined, who was kicked, banned or allowed, and who decided, with a chart of recent days.",
    "إعدادات لكل سيرفر": "Per-server settings",
    "حدد روم التنبيهات والرتب الإدارية والبوتات الموثوقة وحساسية الفحص من الموقع.": "Choose the alerts channel, admin roles, trusted bots and sensitivity from the website.",
    "صلاحيات محمية": "Protected access",
    "تدخل بحساب ديسكورد، ولا يفتح لك إلا السيرفرات اللي عندك فيها Manage Server.": "You log in with Discord and only see servers where you have Manage Server.",
    "الخطط": "Plans",
    "الحماية الأساسية مجانية، والبريميوم يضيف أدوات متقدمة": "Basic protection is free, premium adds advanced tools",
    "🆓 مجاني": "🆓 Free",
    "كل اللي تحتاجه لحماية سيرفرك.": "Everything you need to protect your server.",
    "مراجعة البوتات الجديدة وحجر الصلاحيات الخطيرة": "New bot review and dangerous permission quarantine",
    "كشف الحسابات المشبوهة والهجمات الجماعية": "Suspicious account and raid detection",
    "إحصائيات وسجل نشاط كامل": "Statistics and full activity log",
    "إعدادات لكل سيرفر من لوحة التحكم": "Per-server settings from the dashboard",
    "دعم المطورين عبر نظام التذاكر": "Developer support through tickets",
    "أضف البوت مجاناً": "Add the bot for free",
    "كل المجاني، وفوقه:": "Everything in Free, plus:",
    "القبة الحديدية:": "Iron Dome:",
    "طرد تلقائي لأي حساب أصغر من العمر اللي تحدده، مع رسالة للعضو بتاريخ رجوعه": "automatically kicks any account younger than the age you choose, telling the member when to return",
    "المساعد الذكي:": "Smart assistant:",
    "اسأله عن الأحداث الأمنية بأمر": "ask it about security events with",
    "المحادثة الصوتية:": "Voice chat:",
    "تكلمه بالصوت في روم صوتي": "talk to it in a voice channel",
    "أولوية في الدعم": "Priority support",
    "تواصل للاشتراك": "Contact to subscribe",
    "تواصل مع المطورين للاشتراك": "Contact the developers to subscribe",
    "تسجيل الدخول": "Log in",
    "جارٍ تسجيل الدخول...": "Logging in...",
    "رجوع": "Back",
    "رجوع للسيرفرات": "Back to servers",
    "التذاكر · المطورين": "Tickets · Developers",
    "🆘 التذاكر": "🆘 Tickets",
    "السيرفرات · المطورين": "Servers · Developers",
    "🖥️ السيرفرات": "🖥️ Servers",
    "البريميوم · المطورين": "Premium · Developers",
    "👑 البريميوم": "👑 Premium",
    "✅ تم الحفظ.": "✅ Saved.",
    "سيرفرات مشتركة": "Shared servers",
    "تنتهي خلال 7 أيام": "Ending within 7 days",
    "منتهية": "Expired",
    "كل سيرفرات البوت": "All bot servers",
    "➕ إضافة أو تمديد اشتراك": "➕ Add or extend a subscription",
    "لو السيرفر عنده اشتراك ساري، المدة تنضاف بعد انتهائه. وبعد الانتهاء تنقفل الميزات تلقائياً وتبقى إعداداته محفوظة.": "If the server has an active subscription, the time is added after it. When it ends, the features lock and settings are kept.",
    "السيرفر": "Server",
    "المدة (أيام)": "Duration (days)",
    "شهر": "1 month",
    "3 أشهر": "3 months",
    "سنة": "1 year",
    "ملاحظة (اختياري)": "Note (optional)",
    "👑 تفعيل / تمديد": "👑 Activate / extend",
    "عرض فقط: إضافة الاشتراكات وإلغاؤها للمطوّر الرئيسي.": "View only: the main developer adds and cancels subscriptions.",
    "الاشتراكات": "Subscriptions",
    "اشتراك": "Subscription",
    "👑 فعّال": "👑 Active",
    "⏳ ينتهي قريباً": "⏳ Ending soon",
    "⌛ منتهي": "⌛ Expired",
    "عضو": "Member",
    "بقي": "Left",
    "يوم": "days",
    "انتهى": "Ended",
    "أضافه:": "Added by:",
    "⚠️ البوت مو في هذا السيرفر": "⚠️ The bot is not in this server",
    "إلغاء الاشتراك": "Cancel subscription",
    "ما فيه اشتراكات بعد. أضف أول اشتراك من النموذج فوق 👑": "No subscriptions yet. Add the first one above 👑",
    "حالة البوت · المطورين": "Bot status · Developers",
    "🛡️ حالة البوت": "🛡️ Bot status",
    "جاري التحميل...": "Loading...",
    "دخول الأعضاء للسيرفرات، آخر 30 دقيقة (كل نقطة = دقيقة)": "Members joining servers, last 30 minutes (each dot = 1 minute)",
    "المطورين · لوحة المطورين": "Developers · Developer panel",
    "👥 المطورين": "👥 Developers",
    "عدد المطورين": "Number of developers",
    "كل التذاكر": "All tickets",
    "مفتوحة حالياً": "Open now",
    "انحلّت بواسطتهم": "Resolved by them",
    "ردود المطورين": "Developer replies",
    "➕ إضافة مطوّر جديد": "➕ Add a developer",
    "اكتب آيدي حسابه في ديسكورد (Developer Mode ثم Copy User ID). بيشوف التذاكر وبيقدر يستلمها، بس ما يعدّل إعدادات أي سيرفر إلا بإذن مالكه.": "Enter their Discord user ID (Developer Mode, then Copy User ID). They can see and claim tickets, but change no server settings without the owner’s permission.",
    "إضافة": "Add",
    "🔐 تشفير التذاكر": "🔐 Ticket encryption",
    "● مفعّل": "● Enabled",
    "■ غير مفعّل": "■ Disabled",
    "عناوين التذاكر والرسائل ولقطة فحص البوت وسجل التعديلات مخزّنة مشفّرة (AES) في قاعدة البيانات، والمفتاح في متغيرات Railway وليس في القاعدة. لو تسربت القاعدة أو نسخها، ما ينقرأ منها شي.": "Ticket titles, messages, the bot check and change log are stored encrypted (AES) in the database, and the key is in Railway variables, not in the database. A leaked or copied database reveals nothing.",
    "التذاكر الحين مخزّنة بنص عادي. ولّد مفتاح، وضعه في Railway باسم": "Tickets are stored as plain text. Generate a key and put it in Railway as",
    "، وبعد إعادة التشغيل تتشفّر كل التذاكر القديمة والجديدة تلقائياً.": ", and after a restart all old and new tickets are encrypted automatically.",
    "توليد مفتاح تشفير": "Generate encryption key",
    "توليد المفتاح للمطوّر الرئيسي فقط.": "Only the main developer can generate the key.",
    "🔐 السجل الأمني (آخر": "🔐 Security log (last",
    "حدث)": "events)",
    "إزالة": "Remove",
    "🔧 استلم": "🔧 Claimed",
    "💬 ردود": "💬 Replies",
    "✅ حلّ": "✅ Resolved",
    "⏳ بيده الحين": "⏳ Holding now",
    "↩️ تخلى عن": "↩️ Released",
    "آخر نشاط:": "Last activity:",
    "مفتاح التشفير": "Encryption key",
    "🔑 مفتاح تشفير التذاكر": "🔑 Ticket encryption key",
    "⚠️ هذا المفتاح يظهر": "⚠️ This key is shown",
    "مرة وحدة فقط": "only once",
    "ولا نحفظه. انسخه الحين.": "and we don’t save it. Copy it now.",
    "مفتاحك:": "Your key:",
    "وين تحطه؟": "Where does it go?",
    "افتح Railway ثم خدمة botguard ثم": "Open Railway, then the botguard service, then",
    "ثم": "then",
    "الاسم:": "Name:",
    "، والقيمة: المفتاح اللي فوق، ثم Add.": ", value: the key above, then Add.",
    "انتظر النشر يخلص. بعدها تتشفّر كل التذاكر تلقائياً.": "Wait for the deploy to finish. All tickets are then encrypted automatically.",
    "احتفظ بنسخة من المفتاح في مكان آمن (مدير كلمات مرور).": "Keep a copy in a safe place (a password manager).",
    "لو ضاع المفتاح أو غيّرته بدون ما تحتفظ بالقديم، التذاكر المشفّرة ما تنقرأ مرة ثانية.": "If the key is lost or changed without keeping the old one, encrypted tickets can’t be read again.",
    "ولا ترسله لأحد ولا تصوّره.": "Don’t send or screenshot it.",
    "· ينتهي الاشتراك بعد": "· Subscription ends in",
    "· حماية سيرفرك أولاً · الأوقات تظهر بتوقيت جهازك": "· Your server’s protection first · Times are in your device’s time zone",
    'رتب يمنشنها البوت مع التنبيهات': 'Roles the bot mentions with alerts',
    'الخط الزمني': 'Timeline', 'ما فيه أحداث بعد.': 'No events yet.',
    "فتح الإعدادات": "Open settings",
    "محتاج مساعدة في حل هذي المشاكل؟": "Need help with these problems?",
    "اطلب مساعدة المطورين": "Ask the developers for help",
    "بريميوم فعّال": "Premium active",
    "القبة الحديدية والمساعد الذكي مفتوحين لسيرفرك. ينتهي": "Iron Dome and the smart assistant are unlocked for your server. Ends",
    "الخطة المجانية": "Free plan",
    "البريميوم يفتح القبة الحديدية (طرد الحسابات الجديدة تلقائياً) والمساعد الذكي": "Premium unlocks Iron Dome (auto-kicks new accounts), the smart assistant",
    "والمحادثة الصوتية.": "and voice chat.",
    "الإحصائيات": "Statistics",
    "24 ساعة": "24 hours",
    "7 أيام": "7 days",
    "30 يوم": "30 days",
    "توزيع الأعضاء الجدد حسب الفئة": "New members by category",
    "سليم": "Safe",
    "مشبوه": "Suspicious",
    "عالي الخطورة": "High risk",
    "ما دخل أحد في هذي الفترة.": "No one joined in this period.",
    "من اتخذ القرارات": "Who made decisions",
    "الشخص": "Person",
    "طرد": "Kick",
    "حظر": "Ban",
    "سماح": "Allow",
    "ما فيه قرارات في هذي الفترة.": "No decisions in this period.",
    "النشاط اليومي": "Daily activity",
    "(بتوقيت UTC)": "(UTC)",
    "آخر الأحداث": "Latest events",
    "عرض الكل ←": "View all →",
    "الحدث": "Event",
    "الهدف": "Target",
    "بواسطة": "By",
    "التفاصيل": "Details",
    "ما فيه أحداث بعد. أول ما يدخل بوت أو حساب مشبوه بيظهر هنا.": "No events yet. When a bot or suspicious account joins, it shows here.",
    "تلقائي": "Automatic",
    "سجل النشاط": "Activity log",
    "كل الأحداث": "All events",
    "لا توجد أحداث.": "No events.",
    "→ السابق": "→ Previous",
    "التالي ←": "Next ←",
    "سيرفراتك": "Your servers",
    "تظهر هنا السيرفرات اللي عندك فيها صلاحية Manage Server أو Administrator.": "Servers where you have Manage Server or Administrator appear here.",
    "ما لقينا سيرفرات تقدر تديرها بحسابك.": "No servers found that you can manage.",
    "فتح اللوحة": "Open dashboard",
    "أضف البوت": "Add the bot",
    "الأعضاء الجدد": "New members",
    "حسابات مشبوهة": "Suspicious accounts",
    "بوتات أُضيفت": "Bots added",
    "طُرد": "Kicked",
    "حُظر": "Banned",
    "سُمح لهم": "Allowed",
    "هجمات مكتشفة": "Raids detected",
    "بانتظار القرار": "Pending decision",
    "⚠️ حساب مشبوه": "⚠️ Suspicious account",
    "🤖 دخول بوت": "🤖 Bot joined",
    "✅ بوت موثوق": "✅ Trusted bot",
    "🚨 هجوم جماعي": "🚨 Raid",
    "👢 طرد": "👢 Kick",
    "🔨 حظر": "🔨 Ban",
    "✅ سماح": "✅ Allow",
    "⚙️ تعديل إعدادات": "⚙️ Settings change",
    "🛡️ القبة الحديدية (طرد)": "🛡️ Iron Dome (kick)",
    "🧪 القبة الحديدية (تجريبي)": "🧪 Iron Dome (trial)",
    "⚠️ القبة الحديدية (فشل)": "⚠️ Iron Dome (failed)",
    "🔐 القبة: تحدي تحقق": "🔐 Verification challenge",
    "✅ القبة: نجح التحقق": "✅ Verification passed",
    "🚨 رتبة إدارية أُضيفت": "🚨 Admin role added",
    "🔻 رتبة إدارية سُحبت": "🔻 Admin role removed",
    "👋 إداري خرج": "👋 Admin left",
    "⚠️ تحذير سبام": "⚠️ Spam warning",
    "🔇 ميوت سبام": "🔇 Spam timeout",
    "⚠️ سبام (فشل الميوت)": "⚠️ Spam (timeout failed)",
    "🔑 إذن مطوّر": "🔑 Developer access",
    "روم التنبيهات غير محدد: ما راح توصلك تنبيهات لين تحدده من الإعدادات.": "Alerts channel not set: you get no alerts until you choose it in Settings.",
    "⚠️ روم التنبيهات غير محدد: ما راح توصلك تنبيهات لين تحدده من الإعدادات.": "⚠️ Alerts channel not set: you get no alerts until you choose it in Settings.",
    "⚠️ ما حددت رتبة إدارية: حالياً مالك السيرفر فقط يقدر يستخدم الأزرار والأوامر.": "⚠️ No admin role set: only the server owner can use the buttons and commands.",
    "🔑 أنت تعدّل بإذن مؤقت من مالك السيرفر (تذكرة": "🔑 You are editing with temporary permission from the server owner (ticket",
    "{% else %}، لين تنتهي التذكرة{% endif %}). كل تعديل ينسجل ويوصل مالك السيرفر. الرتب الإدارية والأشخاص المخوّلون والبوتات الموثوقة مقفولة.": "). Every change is logged and sent to the owner. Admin roles, authorized users and trusted bots are locked.",
    "✅ تم حفظ الإعدادات.": "✅ Settings saved.",
    "✅ أُرسلت رسالة التجربة إلى روم التنبيهات.": "✅ Test message sent to the alerts channel.",
    "⚠️ حدد روم التنبيهات واحفظ أولاً.": "⚠️ Choose the alerts channel and save first.",
    "❌ ما قدرت أرسل في الروم. تأكد أن عندي View Channel وSend Messages وEmbed Links هناك.": "❌ Could not send there. Check that I have View Channel, Send Messages and Embed Links.",
    "📣 التنبيهات": "📣 Alerts",
    "روم التنبيهات": "Alerts channel",
    "— غير محدد —": "— Not set —",
    "هنا توصل تنبيهات البوتات الجديدة والحسابات المشبوهة والهجمات مع أزرار القرار.": "Alerts for new bots, suspicious accounts and raids arrive here with decision buttons.",
    "🛡️ من يقدر يتخذ القرارات": "🛡️ Who can make decisions",
    "مالك السيرفر مخوّل دائماً. المخوّلون يقدرون يستخدمون أزرار القرار وأوامر": "The server owner is always authorized. Authorized people can use the decision buttons and the commands",
    "و": "and",
    "الرتب الإدارية": "Admin roles",
    "لا توجد رتب.": "No roles.",
    "أشخاص إضافيون (آيديات)": "Extra people (IDs)",
    "رومات الأوامر المسموحة": "Allowed command channels",
    "إذا ما اخترت شي تشتغل الأوامر العامة (/ping و/help...) في كل الرومات. الإدارة مستثناة دائماً.": "If none are selected, public commands (/ping, /help...) work in all channels. Admins are always exempt.",
    "🤖 مراجعة البوتات الجديدة": "🤖 New bot review",
    "الحجر التلقائي: سحب الصلاحيات الخطيرة من رتبة البوت الجديد لين تقرر (وتنرجع عند السماح)": "Auto quarantine: remove dangerous permissions from the new bot’s role until you decide (restored if allowed)",
    "لو أضاف البوت شخص غير مخوّل": "If an unauthorized person adds a bot",
    "تنبيه فقط": "Alert only",
    "طرد البوت تلقائياً": "Kick the bot automatically",
    "بوتات موثوقة (آيديات): تتسمح تلقائياً بدون تنبيه": "Trusted bots (IDs): allowed automatically without an alert",
    "🕵️ كشف الحسابات المشبوهة": "🕵️ Suspicious account detection",
    "تفعيل فحص الأعضاء الجدد": "Check new members",
    "منشن المالك مع كل تنبيه مشبوه": "Mention the owner with every suspicious alert",
    "الحساب الجديد (أيام): الحساب الأصغر من هذا العمر يعتبر \"جديد\"": "New account (days): accounts younger than this count as “new”",
    "النقاط وحدود التصنيف تحددها من بطاقة \"جدول النقاط\" تحت.": "Set points and category limits in the “Points table” card below.",
    "📊 جدول النقاط": "📊 Points table",
    "كل عضو جديد ياخذ نقاط حسب هذا الجدول، ومجموع نقاطه يحدد فئته. غيّر النقاط على كيفك (0 = ما تُحسب).": "Each new member gets points from this table, and the total decides the category. Change them as you like (0 = not counted).",
    "العلامة": "Sign",
    "تنطبق لما...": "Applies when...",
    "النقاط": "Points",
    "🕒 حساب جديد جداً": "🕒 Very new account",
    "عمر الحساب أقل من يوم": "Account is less than a day old",
    "🕒 حساب جديد": "🕒 New account",
    "🖼️ بدون صورة": "🖼️ No avatar",
    "ما حط صورة شخصية": "Has no profile picture",
    "🔢 اسم فيه أرقام": "🔢 Name with numbers",
    "5 أرقام أو أكثر، أو 4 أرقام في آخر الاسم": "5 or more digits, or 4 digits at the end of the name",
    "🎯 الفئات حسب مجموع النقاط": "🎯 Categories by total points",
    "حد \"مشبوه\" (من كم نقطة)": "“Suspicious” limit (from how many points)",
    "حد \"عالي الخطورة\" (من كم نقطة)": "“High risk” limit (from how many points)",
    "🚫 مكافحة السبام": "🚫 Anti-spam",
    "مجاني": "Free",
    "لو أحد أرسل رسائل كثيرة بسرعة، ياخذ تحذير أو ميوت (Timeout). البوت ما يقرأ محتوى الرسائل، بس يعدّها.": "Someone sending many messages quickly gets a warning or a timeout. The bot does not read message content, it only counts.",
    "تفعيل مكافحة السبام": "Enable anti-spam",
    "عدد الرسائل": "Number of messages",
    "خلال (ثواني)": "Within (seconds)",
    "مدة الميوت (دقائق)": "Timeout length (minutes)",
    "تحذير أول مرة قبل الميوت (لو طفيته ينكتم مباشرة)": "Warn once before the timeout (if off, timeout is immediate)",
    "حذف رسائل السبام": "Delete spam messages",
    "🛡️ القبة الحديدية": "🛡️ Iron Dome",
    "👑 بريميوم": "👑 Premium",
    "🔒 القبة الحديدية ميزة بريميوم. إعداداتك محفوظة وترجع تشتغل أول ما يتفعّل الاشتراك.": "🔒 Iron Dome is a premium feature. Your settings are saved and resume when the subscription is active.",
    "اشترك الحين": "Subscribe now",
    "أي حساب جديد أصغر من العمر اللي تحدده يمر بتحقق: ينكتم ويوصله خاص بصورة أرقام، ولو جاوب صح يبقى. ولو ما جاوب أو غلط 3 مرات ينطرد ويوصله التاريخ اللي يكتمل فيه عمر حسابه. تشتغل على الداخلين الجدد فقط، ولا تمس الأعضاء الموجودين.": "New accounts younger than your limit must verify: they are timed out and get a DM with a number image. A correct answer lets them stay. No answer or 3 wrong tries gets them kicked, with the date their account will be old enough. New joins only, existing members are not touched.",
    "الحالة": "Status",
    "معطّلة": "Off",
    "تجريبية: تسجّل مين كان بيُطرد بدون ما تطرد (أنصح فيها أول يومين)": "Trial: logs who would be kicked without kicking (recommended for the first two days)",
    "فعّالة: تطرد فعلياً": "Active: really kicks",
    "أقل عمر للحساب (أيام)": "Minimum account age (days)",
    "تحقق بصورة أرقام قبل الطرد: العضو ينكتم مؤقتاً ويوصله خاص فيه صورة أرقام، ولو كتبها صح يبقى، وإلا ينطرد": "Number image check before kicking: the member is timed out and gets a DM. A correct answer lets them stay, otherwise they are kicked",
    "مهلة التحقق (دقائق)": "Verification time limit (minutes)",
    "قائمة الاستثناء (آيديات أشخاص ما ينطردون مهما كان عمر حسابهم)": "Exception list (IDs never kicked regardless of account age)",
    "ما تطرد: البوتات، مالك السيرفر، الأشخاص والرتب المخوّلة، ومن عنده Administrator أو Manage Server. ولازم يكون روم التنبيهات محدد وللبوت صلاحية الطرد وإسكات الأعضاء، وإلا تشتغل تجريبي بس.": "Never kicks: bots, the owner, authorized people and roles, or anyone with Administrator or Manage Server. The alerts channel must be set and the bot needs kick and timeout permissions, otherwise it runs as trial only.",
    "👁️ مراقبة الرتب الإدارية": "👁️ Admin role watch",
    "🔒 مراقبة الرتب ميزة بريميوم. إعداداتك محفوظة وترجع تشتغل أول ما يتفعّل الاشتراك.": "🔒 Role watch is a premium feature. Your settings are saved and resume when the subscription is active.",
    "اختر الرتب الإدارية، وينبّهك البوت في روم التنبيهات لما أحد ياخذ رتبة منها أو تنسحب منه، ومن اللي سوّى ذلك، ولما إداري يخرج من السيرفر أو ينطرد أو ينحظر. يحتاج البوت صلاحية \"عرض سجل التدقيق\".": "Choose admin roles. The bot alerts you when someone gets or loses one, who did it, and when an admin leaves, is kicked or banned. Needs “View Audit Log”.",
    "تفعيل مراقبة الرتب": "Enable role watch",
    "الرتب المراقبة": "Watched roles",
    "منشن مالك السيرفر لما تنضاف رتبة إدارية أو يخرج إداري": "Mention the owner when an admin role is added or an admin leaves",
    "🚨 كشف الهجمات الجماعية": "🚨 Raid detection",
    "عدد الحسابات المشبوهة": "Number of suspicious accounts",
    "خلال (ثانية)": "Within (seconds)",
    "مدة التجميع بعد الهجوم (ثانية)": "Grouping time after a raid (seconds)",
    "💾 حفظ الإعدادات": "💾 Save settings",
    "📨 إرسال رسالة تجربة لروم التنبيهات": "📨 Send a test message to the alerts channel",
    "🧾 آخر التعديلات على الإعدادات": "🧾 Latest settings changes",
    "من": "By",
    "الإعداد": "Setting",
    "التغيير": "Change",
    "الوقت": "Time",
    "مطوّر": "Developer",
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
    [/^(.*?) يراجع كل بوت يدخل سيرفرك.*$/, '$1 reviews every bot that joins, detects suspicious accounts and raids, and gives you the decision in one click. Configure everything and follow statistics from the dashboard.'],
    [/^(\d+) اشتراك$/, '$1 subscriptions'],
    [/^\(بعد (\d+) يوم\)\.$/, '(in $1 days).'],
    [/^منهم (\d+) بوت موثوق انسمح له تلقائياً\.$/, '$1 of them were trusted bots, allowed automatically.'],
    [/^صفحة (\d+) من (\d+)$/, 'Page $1 of $2'],
    [/^⚠️ ينقص البوت صلاحيات: (.*)$/, '⚠️ The bot is missing permissions: $1'],
    [/^(، لين تنتهي التذكرة)?\). كل تعديل ينسجل.*$/, function (m, u) { return (u ? ', until the ticket ends' : '') + '). Every change is logged and sent to the owner. Admin roles, authorized users and trusted bots are locked.'; }],
    [/^، ينتهي$/, ', ends'],
    [/^، لين تنتهي التذكرة$/, ', until the ticket ends'],
    [/^عمره أقل من (\d+) يوم \(وأكثر من يوم\)$/, 'Less than $1 days old (and more than one day)'],
    [/^مثال: (\d+) رسائل خلال (\d+) ثانية = (.*) (\d+) دقيقة\..*$/, function (m, n, s, a, d) {
      return 'Example: ' + n + ' messages in ' + s + ' seconds = ' + (a === 'ميوت مباشر' ? 'immediate timeout' : 'warning then timeout') + ' for ' + d + ' minutes. Bots, the owner, authorized people and moderators are exempt. The bot needs Timeout Members, a role above the member, and Manage Messages to delete.';
    }],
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

// ── قائمة ☰ وأقسام الإعدادات ──
(function () {
  var end = document.querySelector('.nav-end');
  var menus = document.querySelectorAll('.topnav, .guild-header .tabs');
  if (end && menus.length) {
    var burger = document.createElement('button');
    burger.type = 'button';
    burger.className = 'btn btn-ghost btn-sm burger';
    burger.textContent = '☰';
    burger.setAttribute('aria-label', 'Menu');
    burger.setAttribute('aria-expanded', 'false');
    var drawer = document.createElement('nav');
    drawer.className = 'drawer';
    document.querySelectorAll('.topnav a, .guild-header .tabs a').forEach(function (link) {
      drawer.appendChild(link.cloneNode(true));
    });
    document.body.appendChild(drawer);
    var en = document.documentElement.lang === 'en';
    var settings = drawer.querySelector('a[href$="/settings"]');
    if (settings) {
      var names = en
        ? ['Alerts', 'Who can decide', 'New bot review', 'Suspicious accounts', 'Points table', 'Anti-spam', 'Iron Dome', 'Admin role watch', 'Raid detection']
        : ['التنبيهات', 'من يتخذ القرارات', 'فحص البوتات الجديدة', 'الحسابات المشبوهة', 'جدول النقاط', 'مكافحة السبام', 'القبة الحديدية', 'مراقبة الرتب', 'كشف الهجوم'];
      var head = document.createElement('button');
      head.type = 'button';
      head.textContent = settings.textContent.trim() + ' ▾';
      var sub = document.createElement('div');
      sub.className = 'sub';
      sub.hidden = true;
      names.forEach(function (name, i) {
        var a = document.createElement('a');
        a.href = settings.getAttribute('href') + '#s' + i;
        a.textContent = name;
        a.onclick = function () { set(false); };
        sub.appendChild(a);
      });
      head.onclick = function () {
        sub.hidden = !sub.hidden;
        head.textContent = settings.textContent.trim() + (sub.hidden ? ' ▾' : ' ▴');
      };
      drawer.replaceChild(head, settings);
      head.after(sub);
    }
    function set(open) {
      document.body.classList.toggle('menu-open', open);
      burger.setAttribute('aria-expanded', String(open));
    }
    burger.onclick = function () { set(!document.body.classList.contains('menu-open')); };
    document.addEventListener('click', function (e) {
      if (!drawer.contains(e.target) && e.target !== burger) set(false);
    });
    end.appendChild(burger);
    document.body.classList.add('has-burger');
  }

  var form = document.querySelector('form.settings');
  if (!form) return;
  var cards = Array.prototype.slice.call(form.querySelectorAll('section.card'));
  var log = document.querySelector('form.settings ~ section.card');
  if (log) cards.push(log);
  var bar = document.createElement('div');
  bar.className = 'sections';
  function show(i) {
    cards.forEach(function (c, n) { c.hidden = n !== i; });
    Array.prototype.forEach.call(bar.children, function (b, n) { b.classList.toggle('on', n === i); });
    try { sessionStorage.setItem('section', i); } catch (e) {}
  }
  cards.forEach(function (card, i) {
    var title = card.querySelector('h3').cloneNode(true);
    title.querySelectorAll('.pill').forEach(function (p) { p.remove(); });
    var b = document.createElement('button');
    b.type = 'button';
    b.textContent = title.textContent.trim();
    b.onclick = function () { show(i); };
    bar.appendChild(b);
  });
  form.parentNode.insertBefore(bar, form);
  // لو فيه خانة غلط داخل قسم مخفي نفتحه عشان تبان
  form.addEventListener('invalid', function (e) {
    var i = cards.indexOf(e.target.closest('section.card'));
    if (i >= 0) show(i);
  }, true);
  var saved = 0;
  try { saved = +sessionStorage.getItem('section') || 0; } catch (e) {}
  function fromHash() {
    var m = /^#s(\d+)$/.exec(location.hash);
    if (m && cards[+m[1]]) { show(+m[1]); return true; }
    return false;
  }
  window.addEventListener('hashchange', fromHash);
  if (!fromHash()) show(cards[saved] ? saved : 0);
})();

// ── الشريط الجانبي والخط الزمني في النظرة العامة ──
(function () {
  var line = document.getElementById('timeline');
  if (!line) return;
  document.body.classList.add('dash');
  document.querySelectorAll('.guild-header .tabs a').forEach(function (a) { a.title = a.textContent.trim(); });
  var rows = Array.prototype.slice.call(document.querySelectorAll('.table-wrap tbody tr'), 0, 5);
  if (!rows.length) return;
  line.textContent = '';
  rows.reverse().forEach(function (row) {
    var item = document.createElement('div');
    var name = document.createElement('b');
    name.textContent = row.cells[0].textContent.trim();
    var time = document.createElement('small');
    time.textContent = row.cells[row.cells.length - 1].textContent.trim();
    item.append(name, document.createElement('i'), time);
    line.appendChild(item);
  });
})();

