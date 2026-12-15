#!/data/data/com.termux/files/usr/bin/bash
# Restart the alert script and the Flask app, each in its own tmux session.
# Run this in Termux (not inside Debian).
#
#   restart         restart both
#   restart pull    git pull first, then restart both

REPO="$HOME/phone-server"

termux-wake-lock 2>/dev/null || true

if [ "$1" = "pull" ]; then
  echo "Pulling the latest code..."
  git -C "$REPO" pull || { echo "git pull failed, nothing was restarted."; exit 1; }
fi

echo "Stopping the old sessions..."
tmux kill-session -t alert 2>/dev/null
tmux kill-session -t flask 2>/dev/null
# Anything left over (anchored so only the Python processes match)
pkill -f 'python[0-9.]* alert\.py$' 2>/dev/null
pkill -f 'python[0-9.]* app\.py$' 2>/dev/null
sleep 2

# start_session <tmux name> <folder in the repo> <script>
# If the script stops, the session stays open on a Debian shell so you can
# attach and read the error.
start_session() {
  tmux new-session -d -s "$1" \
    "proot-distro login debian --bind $REPO:/root/phone-server -- bash -c 'source /root/venvs/main/bin/activate && cd /root/phone-server/$2 && python $3; exec bash'"
}

echo "Starting the alert script and the Flask app..."
start_session alert AlertScript alert.py
start_session flask FlaskApp app.py

echo "Waiting for them to start..."
sleep 10

check() {   # check <script> <tmux name>
  if pgrep -f "python[0-9.]* $1\$" > /dev/null; then
    echo "  running      $1"
  else
    echo "  NOT RUNNING  $1   (see why: tmux attach -t $2)"
  fi
}
check alert.py alert
check app.py flask

echo
tmux ls