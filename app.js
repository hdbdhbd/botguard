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
