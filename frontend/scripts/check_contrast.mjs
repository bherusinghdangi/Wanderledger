// check_contrast.mjs
// Validates WCAG contrast ratios for all design token pairs in the dark theme.

function hexToRgb(hex) {
  let c = hex.replace('#', '').trim();
  if (c.length === 3) {
    c = c.split('').map((x) => x + x).join('');
  }
  const num = parseInt(c, 16);
  return {
    r: (num >> 16) & 255,
    g: (num >> 8) & 255,
    b: num & 255,
  };
}

function relativeLuminance({ r, g, b }) {
  const [rs, gs, bs] = [r, g, b].map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * rs + 0.7152 * gs + 0.0722 * bs;
}

function contrastRatio(hex1, hex2) {
  const l1 = relativeLuminance(hexToRgb(hex1));
  const l2 = relativeLuminance(hexToRgb(hex2));
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

// Tokens from the design system
const TOKENS = {
  bg: '#0B0B0F',
  surface: '#14141A',
  surface2: '#1C1C24',
  border: '#2A2A35',
  text: '#F5F5F7',
  muted: '#A1A1B0',
  cerulean: '#007BA7',
  ceruleanText: '#38A9DB',
  rose: '#FF007F',
  success: '#4ADE80',
  warning: '#FBBF24',
  danger: '#FF6B4A',
  jetBlack: '#0B0B0F',
  white: '#FFFFFF',
};

const PAIRS = [
  { name: 'Primary CTA: Jet-black on Rose', fg: TOKENS.jetBlack, bg: TOKENS.rose, target: 4.5, type: 'normal' },
  { name: 'Secondary Button: White on Cerulean', fg: TOKENS.white, bg: TOKENS.cerulean, target: 4.5, type: 'normal' },
  { name: 'Primary Text on Background', fg: TOKENS.text, bg: TOKENS.bg, target: 4.5, type: 'normal' },
  { name: 'Primary Text on Surface', fg: TOKENS.text, bg: TOKENS.surface, target: 4.5, type: 'normal' },
  { name: 'Primary Text on Surface-2', fg: TOKENS.text, bg: TOKENS.surface2, target: 4.5, type: 'normal' },
  { name: 'Muted Text on Background', fg: TOKENS.muted, bg: TOKENS.bg, target: 4.5, type: 'normal' },
  { name: 'Muted Text on Surface', fg: TOKENS.muted, bg: TOKENS.surface, target: 4.5, type: 'normal' },
  { name: 'Muted Text on Surface-2', fg: TOKENS.muted, bg: TOKENS.surface2, target: 4.5, type: 'normal' },
  { name: 'Cerulean Links/Text on Background', fg: TOKENS.ceruleanText, bg: TOKENS.bg, target: 4.5, type: 'normal' },
  { name: 'Cerulean Links/Text on Surface', fg: TOKENS.ceruleanText, bg: TOKENS.surface, target: 4.5, type: 'normal' },
  { name: 'Cerulean Links/Text on Surface-2', fg: TOKENS.ceruleanText, bg: TOKENS.surface2, target: 4.5, type: 'normal' },
  { name: 'Success Badge Text on Surface-2', fg: TOKENS.success, bg: TOKENS.surface2, target: 4.5, type: 'normal' },
  { name: 'Warning Badge Text on Surface-2', fg: TOKENS.warning, bg: TOKENS.surface2, target: 4.5, type: 'normal' },
  { name: 'Danger Badge Text on Surface-2', fg: TOKENS.danger, bg: TOKENS.surface2, target: 4.5, type: 'normal' },
  { name: 'Rose Text on Background', fg: TOKENS.rose, bg: TOKENS.bg, target: 4.5, type: 'normal' },
  { name: 'Rose Text on Surface', fg: TOKENS.rose, bg: TOKENS.surface, target: 4.5, type: 'normal' },
  { name: 'Focus Ring vs Surface', fg: TOKENS.ceruleanText, bg: TOKENS.surface, target: 3.0, type: 'ui' },
  { name: 'Border vs Surface', fg: TOKENS.border, bg: TOKENS.surface, target: 1.2, type: 'subtle_ui' },
];

console.log('='.repeat(95));
console.log('WCAG Contrast Ratio Audit (Design Tokens)');
console.log('='.repeat(95));
console.log(
  `${'Pair Name'.padEnd(40)} | ${'FG'.padEnd(9)} | ${'BG'.padEnd(9)} | ${'Ratio'.padEnd(8)} | ${'Target'.padEnd(8)} | Status`
);
console.log('-'.repeat(95));

let hasFailures = false;

for (const pair of PAIRS) {
  const ratio = contrastRatio(pair.fg, pair.bg);
  const ratioStr = `${ratio.toFixed(2)}:1`;
  const targetStr = `${pair.target.toFixed(1)}:1`;
  const passed = ratio >= pair.target;
  const statusStr = passed ? 'PASS ✓' : 'FAIL ✗';

  if (!passed) hasFailures = true;

  console.log(
    `${pair.name.padEnd(40)} | ${pair.fg.padEnd(9)} | ${pair.bg.padEnd(9)} | ${ratioStr.padEnd(8)} | ${targetStr.padEnd(8)} | ${statusStr}`
  );
}

console.log('='.repeat(95));

if (hasFailures) {
  console.error('\n✗ Error: One or more token pairs failed WCAG minimum contrast requirements.\n');
  process.exit(1);
} else {
  console.log('\n✓ Success: All token pairs meet or exceed WCAG requirements.\n');
  process.exit(0);
}
