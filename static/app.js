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
