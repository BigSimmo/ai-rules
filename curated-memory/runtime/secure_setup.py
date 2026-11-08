"""Human-only masked key entry. No API call or automatic activation."""
import datetime
import json
from credential_store import WindowsCredentialStore


def submit_key(value, account_confirmed, store, policy, *, expected_version=None,
               replacement_confirmed=False):
    if (not isinstance(policy, dict) or policy.get('enabled') is not False
            or policy.get('authority') != 'explicit-human-standing-exception'
            or not isinstance(policy.get('approval_reference'), str)
            or not policy['approval_reference'].strip()):
        raise PermissionError('Approved inactive policy required; existing activation must be investigated first')
    if account_confirmed is not True:
        raise PermissionError('Confirm the intended Supermemory account before storing its key')
    replacing = expected_version is not None
    if replacing:
        if replacement_confirmed is not True:
            raise PermissionError('Confirm replacement of the existing dedicated credential')
        store.replace(value, expected_version, confirmed=True)
    else:
        store.create(value)
    return {'state': ('credential_replaced_commissioning_pending' if replacing
                      else 'credential_stored_commissioning_pending'),
            'account_confirmed_by_user': True, 'account_verified_by_provider': False,
            'provider_calls': 0,
            'recorded_utc': datetime.datetime.now(datetime.timezone.utc).isoformat()}


def write_status(receipt, path):
    try:
        path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
        return True
    except OSError:
        return False


def main():
    import tkinter as tk
    from tkinter import messagebox
    from server import STATE, POLICY
    store = WindowsCredentialStore()
    expected_version = store.version()
    replacing = expected_version is not None
    root = tk.Tk()
    root.title('Supermemory secure key replacement' if replacing else 'Supermemory secure key setup')
    root.geometry('690x400')
    root.resizable(False, False)
    tk.Label(root, text='Dedicated Supermemory API key', font=('Segoe UI', 15)).pack(pady=(18, 8))
    tk.Label(root, text='Create the key in your intended Supermemory account at console.supermemory.ai.\n'
             'Paste it only into this masked field. It stays in Windows Credential Manager.\n'
             'This helper makes no provider calls and does not activate saving.',
             justify='left').pack(padx=18, anchor='w')
    field = tk.Entry(root, show='*', width=75)
    field.pack(padx=18, pady=15)
    confirmed = tk.BooleanVar(value=False)
    tk.Checkbutton(root, text='I created this dedicated key in my intended Supermemory account.',
                   variable=confirmed).pack(padx=14, anchor='w')
    replacement_confirmed = tk.BooleanVar(value=False)
    if replacing:
        tk.Checkbutton(root, text='Replace only Josh.Supermemory.CuratedSaveOnly.v1 with this new key.',
                       variable=replacement_confirmed).pack(padx=14, pady=(8, 0), anchor='w')
        tk.Label(root, text='The previous credential is kept until the single secure write succeeds.').pack(pady=(8, 0))

    def store_key():
        try:
            if not POLICY.is_file():
                raise PermissionError('Approved local setup is missing')
            policy = json.loads(POLICY.read_text(encoding='utf-8'))
            receipt = submit_key(field.get(), confirmed.get(), store, policy,
                                 expected_version=expected_version,
                                 replacement_confirmed=replacement_confirmed.get())
            field.delete(0, tk.END)
        except FileExistsError:
            field.delete(0, tk.END)
            messagebox.showerror('Existing key preserved', 'The dedicated key already exists. It was not replaced.', parent=root)
            return
        except (PermissionError, ValueError, FileNotFoundError):
            field.delete(0, tk.END)
            messagebox.showerror('Setup incomplete',
                'Confirm the account and replacement (when shown), and enter a valid key.\n'
                'If the credential changed or is missing, close and reopen this helper.\n'
                'No activation was performed.', parent=root)
            return
        except Exception:
            field.delete(0, tk.END)
            messagebox.showerror('Setup incomplete', 'Secure setup could not finish. No automatic retry or activation was performed.', parent=root)
            return
        if not write_status(receipt, STATE / 'credential-setup-status.json'):
            messagebox.showinfo('Key stored; receipt unavailable',
                'The key was stored securely, but the status receipt could not be written.\n'
                'Saving remains inactive. Return to Codex for inspection; do not re-enter the key.', parent=root)
            root.destroy()
            return
        messagebox.showinfo('Key stored securely', 'The key is stored. Account/access commissioning is still required before activation.\nReturn to Codex and say: Key entered.', parent=root)
        root.destroy()

    tk.Button(root, text='Replace securely' if replacing else 'Store securely',
              command=store_key, width=20).pack(pady=14)
    tk.Label(root, text='Never paste the key into chat. Closing this window leaves saving inactive.').pack()
    field.focus_set()
    root.mainloop()


if __name__ == '__main__':
    main()
