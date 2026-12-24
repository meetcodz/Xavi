import { describe, expect, it } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

describe('Xavi UI & configuration sanity', () => {
  it('defines strict CSP without external CDN fonts', () => {
    const html = readFileSync(resolve(__dirname, '../../index.html'), 'utf-8');
    expect(html).toContain("Content-Security-Policy");
    expect(html).not.toContain('fonts.googleapis.com');
  });

  it('ships monochrome graphite CSS tokens without glowing status-dot pills', () => {
    const css = readFileSync(resolve(__dirname, '../styles.css'), 'utf-8');
    expect(css).toContain('--bg-base: #0e0e10');
    expect(css).toContain('.header-status');
    expect(css).not.toContain('.status-dot');
    expect(css).toContain('.hud-stepper');
    expect(css).toContain('.source-row');
    expect(css).toContain('.profile-chip');
    expect(css).toContain('.hotkey-row');
  });

  it('keeps redesigned icon and Windows ICO present', () => {
    expect(existsSync(resolve(__dirname, '../../assets/xavi-icon.png'))).toBe(true);
    expect(existsSync(resolve(__dirname, '../../assets/xavi-icon.ico'))).toBe(true);
  });
});
