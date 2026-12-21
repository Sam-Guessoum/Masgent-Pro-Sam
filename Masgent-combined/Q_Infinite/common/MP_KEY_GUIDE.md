# Materials Project key

Last verified: 2026-08-24

All workflows load the credential only through `common/mp_credentials.py`. Precedence is `MP_API_KEY`, the file selected by `Q_INFINITE_MP_KEY_FILE`, then the default private file `common/.secrets/mp_api_key`. Never place a real key in source code or workflow JSON.

`.secrets` is hidden; use `ls -la common` to see it. Edit the default key with:

```bash
nano /path/to/Q_Infinite/common/.secrets/mp_api_key
```

Store only the raw key on one line, without quotes or an `MP_API_KEY=` prefix. Then enforce permissions and verify the loader:

```bash
chmod 700 /path/to/Q_Infinite/common/.secrets
chmod 600 /path/to/Q_Infinite/common/.secrets/mp_api_key
cd /path/to/Q_Infinite
python3 -c "from common.mp_credentials import credential_status; print(credential_status())"
```

The status command reports only the credential source and never prints the key. Revoke and rotate any key that has appeared in chat, logs, or an old archive.
