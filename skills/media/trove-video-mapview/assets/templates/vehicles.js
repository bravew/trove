/* Crisp directional SVG vehicles for car, high-speed train, and airplane.
 * All vehicles face North (0 deg, upward) in their canonical SVG coordinate space.
 */
(function () {
  function svgForMode(mode, accentColor) {
    if (mode === 'plane') {
      const fill = accentColor || '#F43F5E';
      return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
        <defs>
          <filter id="sh" x="-20%" y="-20%" width="140%" height="140%">
            <feDropShadow dx="0" dy="3" stdDeviation="2.5" flood-color="#000" flood-opacity="0.45"/>
          </filter>
        </defs>
        <g filter="url(#sh)">
          <path d="M32 4 C34.5 4 36 8 36 13 L36 24 L58 37 L58 43 L36 36 L36 49 L44 55 L44 59 L32 56 L20 59 L20 55 L28 49 L28 36 L6 43 L6 37 L28 24 L28 13 C28 8 29.5 4 32 4 Z"
            fill="#FFFFFF" stroke="${fill}" stroke-width="2.5" stroke-linejoin="round"/>
          <path d="M32 8 C33.4 8 34.2 11 34.2 15 L34.2 48 L32 52 L29.8 48 L29.8 15 C29.8 11 30.6 8 32 8 Z"
            fill="${fill}" opacity="0.9"/>
        </g>
      </svg>`;
    }

    if (mode === 'train') {
      const fill = accentColor || '#06B6D4';
      return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
        <defs>
          <filter id="sh" x="-20%" y="-20%" width="140%" height="140%">
            <feDropShadow dx="0" dy="2" stdDeviation="2" flood-color="#000" flood-opacity="0.45"/>
          </filter>
        </defs>
        <g filter="url(#sh)">
          <rect x="23" y="8" width="18" height="48" rx="9" fill="#FFFFFF" stroke="${fill}" stroke-width="2.8"/>
          <path d="M25 22 C25 14 28 10 32 10 C36 10 39 14 39 22 Z" fill="#0F172A"/>
          <rect x="26" y="25" width="12" height="24" rx="3" fill="${fill}" opacity="0.22"/>
          <line x1="27" y1="30" x2="37" y2="30" stroke="${fill}" stroke-width="2.2" stroke-linecap="round"/>
          <line x1="27" y1="44" x2="37" y2="44" stroke="${fill}" stroke-width="2.2" stroke-linecap="round"/>
          <circle cx="28" cy="14" r="1.4" fill="#38BDF8"/>
          <circle cx="36" cy="14" r="1.4" fill="#38BDF8"/>
        </g>
      </svg>`;
    }

    if (mode === 'ship') {
      const fill = accentColor || '#FBBF24';
      return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
        <path d="M32 4 C40 12 43 22 43 34 L41 56 Q32 61 23 56 L21 34 C21 22 24 12 32 4 Z"
          fill="#FFFFFF" stroke="${fill}" stroke-width="2.8" stroke-linejoin="round"/>
        <rect x="26" y="22" width="12" height="28" rx="4" fill="#CBD5E1"/>
        <rect x="28" y="40" width="8" height="7" rx="2" fill="${fill}"/>
        <circle cx="32" cy="29" r="3" fill="#0EA5E9"/>
      </svg>`;
    }

    const fill = accentColor || '#F59E0B';
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
      <defs>
        <filter id="sh" x="-20%" y="-20%" width="140%" height="140%">
          <feDropShadow dx="0" dy="2" stdDeviation="2" flood-color="#000" flood-opacity="0.45"/>
        </filter>
      </defs>
      <g filter="url(#sh)">
        <rect x="21" y="10" width="22" height="44" rx="8" fill="#FFFFFF" stroke="${fill}" stroke-width="2.8"/>
        <path d="M24 23 C24 18 27 16 32 16 C37 16 40 18 40 23 L38 29 L26 29 Z" fill="#0F172A"/>
        <rect x="25" y="31" width="14" height="12" rx="3" fill="${fill}" opacity="0.28"/>
        <path d="M25 45 L39 45 L38 49 L26 49 Z" fill="#1E293B"/>
        <rect x="24" y="11" width="4" height="2.4" rx="1" fill="#FEF08A"/>
        <rect x="36" y="11" width="4" height="2.4" rx="1" fill="#FEF08A"/>
      </g>
    </svg>`;
  }

  function badgeIconSvg(mode) {
    if (mode === 'plane') {
      return '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg>';
    }
    if (mode === 'train') {
      return '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12 2c-4 0-8 .5-8 4v9.5A3.5 3.5 0 0 0 7.5 19L6 20.5v.5h12v-.5L16.5 19a3.5 3.5 0 0 0 3.5-3.5V6c0-3.5-4-4-8-4zM7.5 17a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm3.5-7H6V6h5v4zm2 0V6h5v4h-5zm3.5 7a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z"/></svg>';
    }
    if (mode === 'ship') {
      return '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M4 21c1.4 0 2.700-.5 4-1.3 2.400 1.700 5.600 1.700 8 0 1.300.8 2.600 1.300 4 1.300h2v-2h-2c-.4 0-.7 0-1-.1l1.900-6.700L19 11.600V7h-3V4h-2V1h-4v3H8v3H5v4.600l-1.900.6L5 18.900c-.3.1-.7.1-1 .1H2v2h2zM7 9h10v1.900l-5-1.600-5 1.600V9z"/></svg>';
    }
    return '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M18.92 6.01C18.72 5.42 18.16 5 17.5 5h-11c-.66 0-1.21.42-1.42 1.01L3 12v8a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1h12v1a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-8l-2.08-5.99zM6.5 16a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm11 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zM5 11l1.5-4.5h11L19 11H5z"/></svg>';
  }

  function svgToDataUrl(svg) {
    return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  }

  const imageCache = new Map();
  function getVehicleImage(mode, color) {
    const key = `${mode}:${color || ''}`;
    if (imageCache.has(key)) return imageCache.get(key);
    const img = new Image();
    img.src = svgToDataUrl(svgForMode(mode, color));
    imageCache.set(key, img);
    return img;
  }

  window.TravelMapVehicles = {
    svgForMode,
    badgeIconSvg,
    svgToDataUrl,
    getVehicleImage,
  };
})();
