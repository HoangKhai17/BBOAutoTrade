export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: { extend: {
    colors: { bg:'#eef0f6', line:'#e4e7ef', ink:'#141a2e', sub:'#4a5470', mute:'#8791a8', accent:'#4f46e5', accentbg:'#eceeff', up:'#13803f', upbg:'#e4f5ea', down:'#d92d3a', downbg:'#fdeaec' },
    fontFamily: { sans:['Inter','Noto Sans','ui-sans-serif','system-ui','sans-serif'], mono:['JetBrains Mono','ui-monospace','Menlo','monospace'] },
  } },
  plugins: [],
}
