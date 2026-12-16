# Instalacja agenta backupu na malince — krok po kroku

Kolejność ma znaczenie: najpierw malinka (agent + klucz), potem serwer (konfiguracja).
Po każdym kroku jest podane, **jak sprawdzić, że działa**.

---

## Krok 1 — SERWER: klucz i katalogi

```bash
sudo mkdir -p /etc/jarvis /opt/jarvis/scripts
sudo chmod 0750 /etc/jarvis

# klucz wyłącznie do backupu, bez hasła (ma działać z crona)
sudo ssh-keygen -t ed25519 -N '' -C 'jarvis-backup serwer->malinka' -f /root/.ssh/jarvis_backup

sudo apt install -y rsync curl

# konfiguracja dla backup.sh i agenta (PI_HOST, DISCORD_WEBHOOK)
sudo install -m 0640 backup-malinka.env /etc/jarvis/backup-malinka.env
sudo nano /etc/jarvis/backup-malinka.env

# klucz publiczny do wklejenia na malince:
sudo cat /root/.ssh/jarvis_backup.pub
```

**Weryfikacja:** `/root/.ssh/jarvis_backup.pub` istnieje.

---

## Krok 2 — MALINKA: agent i konto backupowe

```bash
sudo install -m 0755 jarvis-backup-agent.sh /usr/local/bin/jarvis-backup-agent.sh
sudo useradd -m -s /bin/bash bkp
sudo install -d -m 0700 -o bkp -g bkp /home/bkp/.ssh

# sudoers: konto 'bkp' może uruchomić WYŁĄCZNIE ten jeden skrypt
echo 'bkp ALL=(root) NOPASSWD: SETENV: /usr/local/bin/jarvis-backup-agent.sh' \
  | sudo tee /etc/sudoers.d/jarvis-backup
sudo chmod 0440 /etc/sudoers.d/jarvis-backup
sudo visudo -c            # MUSI wypisać "parsed OK"

# authorized_keys — jedna linia wg wzoru z authorized_keys.example
sudo -u bkp tee /home/bkp/.ssh/authorized_keys >/dev/null <<'EOF'
restrict,command="/usr/local/bin/jarvis-backup-agent.sh" ssh-ed25519 AAAA<TU_KLUCZ_Z_KROKU_1> jarvis-backup
EOF
sudo chmod 600 /home/bkp/.ssh/authorized_keys
```

**Weryfikacja (z serwera):**

```bash
ssh -i /root/.ssh/jarvis_backup bkp@malinka ping
# -> pong malinka 2026-08-25T03:00:01+02:00

ssh -i /root/.ssh/jarvis_backup bkp@malinka           # bez polecenia
# -> jarvis-backup-agent: odrzucono (brak polecenia...)   <-- tak ma być!

ssh -i /root/.ssh/jarvis_backup bkp@malinka 'rm -rf /'
# -> odrzucono (polecenie spoza białej listy)              <-- tak ma być!
```

Jeśli trzeci test **nie** zostanie odrzucony — zatrzymaj się i popraw `authorized_keys`.
