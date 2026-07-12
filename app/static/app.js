document.querySelectorAll('[data-post]').forEach((button) => {
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const token = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const response = await fetch(button.dataset.post, {
        method: 'POST',
        headers: {'X-CSRF-Token': token},
      });
      if (!response.ok) throw new Error('操作失败');
      location.reload();
    } catch (error) {
      alert(error.message);
    } finally {
      button.disabled = false;
    }
  });
});

const sendForm = document.getElementById('send-sms-form');
if (sendForm) {
  sendForm.addEventListener('submit', (event) => {
    const recipient = sendForm.elements.recipient.value;
    const content = sendForm.elements.content.value;
    const preview = `确认立即向 ${recipient} 发送以下短信？\n\n${content}`;
    if (!window.confirm(preview)) event.preventDefault();
  });
}
