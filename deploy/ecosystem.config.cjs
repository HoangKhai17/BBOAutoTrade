// Alternative to systemd: pm2 start deploy/ecosystem.config.cjs && pm2 save && pm2 startup
// Note: pm2 kills the whole process tree on restart only with treekill=true; keep it false so the bot survives.
const path = require('path')
const ROOT = path.resolve(__dirname, '..')
module.exports = {
  apps: [{
    name: 'r1-trader',
    cwd: path.join(ROOT, 'backend'),
    script: path.join(ROOT, 'backend', 'run.sh'),
    interpreter: 'bash',
    treekill: false,
    autorestart: true,
    restart_delay: 3000,
    env: { PYTHONUNBUFFERED: '1' },
  }],
}
