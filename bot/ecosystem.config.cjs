// Optional pm2 config. Unique app name: r1-fast-mempool (will not collide with other pm2 bots).
// Pick ONE process manager: pm2 OR systemd OR ./start.sh — do not run two at once.
//
// Start from this directory:
//   pm2 start ecosystem.config.cjs
//   pm2 save
//   pm2 startup    # follow the printed command so it survives reboot
//
// Status / stop:
//   pm2 status r1-fast-mempool
//   pm2 logs r1-fast-mempool
//   pm2 stop r1-fast-mempool
//   pm2 delete r1-fast-mempool

module.exports = {
  apps: [
    {
      name: "r1-fast-mempool",
      cwd: __dirname,
      script: "bot.py",
      interpreter: "python3",
      interpreter_args: "-u",
      autorestart: true,
      max_restarts: 50,
      min_uptime: "10s",
      restart_delay: 5000,
      out_file: "stdout.log",
      error_file: "stdout.log",
      merge_logs: true,
    },
  ],
};
