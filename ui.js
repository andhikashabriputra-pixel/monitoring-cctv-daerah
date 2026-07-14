/* =========================================================
   ui.js
   Toast notifikasi (auto hilang, tidak perlu klik OK) dan
   modal konfirmasi custom, dipakai di dashboard.py &
   camera_manager.py sebagai pengganti alert()/confirm()
   bawaan browser.

   Cara pakai:
     UIToast('Pesan berhasil', 'success');
     UIToast('Pesan gagal', 'error');

     const ok = await UIConfirm('Judul', 'Pesan detail...');
     if (ok) { ...lanjutkan aksi... }
   ========================================================= */

(function () {

    function ensureToastContainer() {
        let el = document.getElementById('ui-toast-container');
        if (!el) {
            el = document.createElement('div');
            el.id = 'ui-toast-container';
            el.className = 'ui-toast-container';
            document.body.appendChild(el);
        }
        return el;
    }

    const ICONS = { success: '\u2713', error: '\u2715', info: 'i' };

    window.UIToast = function (message, type, duration) {
        type = type || 'success';
        duration = duration || 2400;

        const container = ensureToastContainer();

        const toast = document.createElement('div');
        toast.className = 'ui-toast ' + type;

        const icon = document.createElement('span');
        icon.className = 'ui-toast-icon';
        icon.textContent = ICONS[type] || ICONS.info;

        const msg = document.createElement('span');
        msg.className = 'ui-toast-msg';
        msg.textContent = message;

        toast.appendChild(icon);
        toast.appendChild(msg);
        container.appendChild(toast);

        setTimeout(function () {
            toast.classList.add('hide');
            setTimeout(function () { toast.remove(); }, 200);
        }, duration);

        return toast;
    };

    window.UIConfirm = function (title, message, options) {
        options = options || {};
        const confirmLabel = options.confirmLabel || 'Ya, Hapus';
        const cancelLabel = options.cancelLabel || 'Batal';
        const danger = options.danger !== false;

        return new Promise(function (resolve) {
            const backdrop = document.createElement('div');
            backdrop.className = 'ui-modal-backdrop';

            const box = document.createElement('div');
            box.className = 'ui-modal-box';

            const iconEl = document.createElement('div');
            iconEl.className = 'ui-modal-icon';
            iconEl.textContent = danger ? '!' : 'i';

            const titleEl = document.createElement('h3');
            titleEl.className = 'ui-modal-title';
            titleEl.textContent = title;

            const msgEl = document.createElement('p');
            msgEl.className = 'ui-modal-message';
            msgEl.textContent = message;

            const actions = document.createElement('div');
            actions.className = 'ui-modal-actions';

            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'ui-modal-btn cancel';
            cancelBtn.textContent = cancelLabel;

            const confirmBtn = document.createElement('button');
            confirmBtn.type = 'button';
            confirmBtn.className = 'ui-modal-btn ' + (danger ? 'danger' : 'primary');
            confirmBtn.textContent = confirmLabel;

            actions.appendChild(cancelBtn);
            actions.appendChild(confirmBtn);

            box.appendChild(iconEl);
            box.appendChild(titleEl);
            box.appendChild(msgEl);
            box.appendChild(actions);
            backdrop.appendChild(box);

            function close(result) {
                backdrop.remove();
                resolve(result);
            }

            cancelBtn.addEventListener('click', function () { close(false); });
            confirmBtn.addEventListener('click', function () { close(true); });
            backdrop.addEventListener('click', function (e) {
                if (e.target === backdrop) close(false);
            });

            document.body.appendChild(backdrop);
            confirmBtn.focus();
        });
    };

})();
