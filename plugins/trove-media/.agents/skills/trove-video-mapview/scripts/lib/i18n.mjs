const DICTIONARIES = {
  en: {
    modes: { car: 'Car', train: 'High-Speed Train', plane: 'Airplane', ship: 'Cruise Ship' },
    views: { globe: '3D Globe', terrain: 'Terrain' },
    distance: 'Distance',
    total: 'Total',
    leg: 'Leg',
  },
  'zh-CN': {
    modes: { car: '汽车自驾', train: '高速铁路', plane: '航空飞行', ship: '邮轮航行' },
    views: { globe: '3D 地球视角', terrain: '地形视角' },
    distance: '里程',
    total: '全程',
    leg: '路段',
  },
  'zh-TW': {
    modes: { car: '汽車駕車', train: '高速鐵路', plane: '航空飛行', ship: '郵輪航行' },
    views: { globe: '3D 地球視角', terrain: '地形視角' },
    distance: '里程',
    total: '全程',
    leg: '路段',
  },
  ja: {
    modes: { car: '自動車', train: '新幹線・鉄道', plane: '航空機', ship: 'クルーズ船' },
    views: { globe: '3D 地球儀', terrain: '地形マップ' },
    distance: '距離',
    total: '総距離',
    leg: '区間',
  },
  ko: {
    modes: { car: '자동차', train: '고속열차', plane: '항공기', ship: '크루즈선' },
    views: { globe: '3D 지구본', terrain: '지형 지도' },
    distance: '거리',
    total: '총 거리',
    leg: '구간',
  },
  fr: {
    modes: { car: 'Voiture', train: 'Train à grande vitesse', plane: 'Avion', ship: 'Navire' },
    views: { globe: 'Globe 3D', terrain: 'Relief' },
    distance: 'Distance',
    total: 'Total',
    leg: 'Étape',
  },
  es: {
    modes: { car: 'Coche', train: 'Tren de alta velocidad', plane: 'Avión', ship: 'Crucero' },
    views: { globe: 'Globo 3D', terrain: 'Terreno' },
    distance: 'Distancia',
    total: 'Total',
    leg: 'Tramo',
  },
  de: {
    modes: { car: 'Auto', train: 'Hochgeschwindigkeitszug', plane: 'Flugzeug', ship: 'Kreuzfahrtschiff' },
    views: { globe: '3D-Globus', terrain: 'Gelände' },
    distance: 'Distanz',
    total: 'Gesamt',
    leg: 'Abschnitt',
  },
  it: {
    modes: { car: 'Auto', train: 'Treno Alta Velocità', plane: 'Aereo', ship: 'Nave da crociera' },
    views: { globe: 'Globo 3D', terrain: 'Terreno' },
    distance: 'Distanza',
    total: 'Totale',
    leg: 'Tratta',
  },
  pt: {
    modes: { car: 'Carro', train: 'Trem-Bala', plane: 'Avião', ship: 'Navio' },
    views: { globe: 'Globo 3D', terrain: 'Terreno' },
    distance: 'Distância',
    total: 'Total',
    leg: 'Trecho',
  },
  ar: {
    modes: { car: 'سيارة', train: 'قطار سريع', plane: 'طائرة', ship: 'سفينة سياحية' },
    views: { globe: 'كرة أرضية 3D', terrain: 'تضاريس' },
    distance: 'المسافة',
    total: 'الإجمالي',
    leg: 'مرحلة',
  },
  ru: {
    modes: { car: 'Автомобиль', train: 'Скоростной поезд', plane: 'Самолёт', ship: 'Лайнер' },
    views: { globe: '3D Глобус', terrain: 'Рельеф' },
    distance: 'Расстояние',
    total: 'Всего',
    leg: 'Этап',
  },
};

const RTL_LANGS = new Set(['ar', 'he', 'fa', 'ur']);

export function normalizeLocale(language = 'en', region = '') {
  const raw = String(language || 'en').trim();
  const base = raw.split(/[-_]/)[0].toLowerCase();
  let langKey = raw;
  if (DICTIONARIES[raw]) {
    langKey = raw;
  } else if (raw.toLowerCase() === 'zh-cn' || raw.toLowerCase() === 'zh-hans' || raw.toLowerCase() === 'zh') {
    langKey = 'zh-CN';
  } else if (raw.toLowerCase() === 'zh-tw' || raw.toLowerCase() === 'zh-hk' || raw.toLowerCase() === 'zh-hant') {
    langKey = 'zh-TW';
  } else if (DICTIONARIES[base]) {
    langKey = base;
  } else {
    langKey = 'en';
  }

  return {
    language: raw || 'en',
    dictKey: langKey,
    region: region ? String(region).trim().toUpperCase() : '',
    rtl: RTL_LANGS.has(base),
  };
}

export function isRtl(language = 'en') {
  return normalizeLocale(language).rtl;
}

export function getHudStrings(language = 'en') {
  const { dictKey, rtl } = normalizeLocale(language);
  const dict = DICTIONARIES[dictKey] || DICTIONARIES.en;
  return {
    ...dict,
    rtl,
    arrow: rtl ? '←' : '→',
  };
}

const IMPERIAL_REGIONS = new Set(['US', 'GB', 'LR', 'MM']);

export function resolveUnits(units, region = '') {
  if (units && String(units).toLowerCase() !== 'auto') {
    const norm = String(units).trim().toLowerCase();
    if (norm === 'imperial' || norm === 'metric') return norm;
    throw new Error(`Unsupported units "${units}". Expected "auto", "metric", or "imperial".`);
  }
  const normRegion = String(region || '').trim().toUpperCase();
  return IMPERIAL_REGIONS.has(normRegion) ? 'imperial' : 'metric';
}

export function formatStopLabel(stop, bilingual = false) {
  if (!stop) return '';
  const name = stop.name || stop.localName || '';
  const local = stop.localName || '';
  if (bilingual && local && local !== name) {
    return `${name} · ${local}`;
  }
  return name;
}

export function formatDistance(km, units = 'metric', language = 'en') {
  const safeKm = Math.max(0, Number(km) || 0);
  const isImperial = String(units).toLowerCase() === 'imperial';
  const value = isImperial ? safeKm * 0.621371 : safeKm;
  const unitLabel = isImperial ? 'mi' : 'km';
  const decimals = value < 25 ? 1 : 0;
  try {
    const formatted = new Intl.NumberFormat(language || 'en', {
      maximumFractionDigits: decimals,
      minimumFractionDigits: decimals,
    }).format(value);
    return `${formatted} ${unitLabel}`;
  } catch {
    return `${value.toFixed(decimals)} ${unitLabel}`;
  }
}
