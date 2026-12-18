"""Two deliberately separate trust boundaries: Lottie data and reviewed code."""
from __future__ import annotations

import json
import math
import re
import shutil
from pathlib import Path

import media


# Keep this subset auditable. In particular only the asset adapter may emit paths.
SHAPES = {'gr','rc','el','sh','tr','fl','st','sr','tm'}
LAYER_FIELDS = set('ddd ind ty nm sr ks ao shapes ip op st bm hd refId w h'.split())
ASSET_FIELDS = set('id w h u p e layers'.split())


def check_tree(value: object, key: str='', depth: int=0) -> None:
    if depth>30:
        raise ValueError('Lottie exceeds nesting limit')
    if isinstance(value,dict):
        if value.get('ty')=='gr':
            # lottie-web never fires DOMLoaded without the closing transform; fail here, not in a render timeout.
            items = value.get('it')
            if not isinstance(items,list) or not items or not isinstance(items[-1],dict) or items[-1].get('ty')!='tr':
                raise ValueError('each Lottie shape group must end with its transform (ty "tr")')
        for field,child in value.items():
            if not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]*',field) or field in {
                'constructor','prototype','expr','expression','script','href','url','src','fonts','chars',
                'ef','effects','assets','layers','events','masksProperties','className','cl','ln','tgs',
            }:
                raise ValueError('unsupported Lottie field')
            check_tree(child,field,depth+1)
    elif isinstance(value,list):
        for item in value:
            check_tree(item,key,depth+1)
    elif isinstance(value,str):
        if key not in ('nm','mn','refId','ty','n') or not re.fullmatch(r'[\w .-]{0,120}',value):
            raise ValueError('no Lottie expressions, paths or active content')
        if key=='ty' and value not in SHAPES:
            raise ValueError('unsupported Lottie shape')
    elif not isinstance(value,(int,float)) or not math.isfinite(value) or abs(value)>1e8:
        raise ValueError('invalid Lottie scalar')


def lottie(path: Path, public: Path) -> dict:
    data = media.read_json(path)
    if set(data)-{'v','fr','ip','op','w','h','nm','ddd','layers','assets'}:
        raise ValueError('unsupported Lottie root fields')
    if not re.fullmatch(r'\d+(?:\.\d+){1,3}',str(data.get('v',''))):
        raise ValueError('expected versioned Lottie JSON')
    for key in ('fr','ip','op','w','h'):
        if type(data.get(key)) not in (int,float) or not math.isfinite(data[key]):
            raise ValueError(f'invalid Lottie {key}')
    if not (0<data['fr']<=240 and data['ip']==0 and 0<data['op']<=100000 and 0<data['w']<=8192 and 0<data['h']<=8192):
        raise ValueError('invalid Lottie canvas, frame rate or timing; export with in-point zero')
    check_tree(data.get('nm',''),'nm')
    if data.get('ddd',0)!=0:
        raise ValueError('only 2D Lottie is supported')
    assets = data.get('assets',[])
    if not isinstance(assets,list) or len(assets)>128:
        raise ValueError('invalid or oversized Lottie asset table')
    table = {}
    for index,item in enumerate(assets):
        if not isinstance(item,dict) or set(item)-ASSET_FIELDS:
            raise ValueError('unsupported Lottie asset')
        identifier = item.get('id')
        if not isinstance(identifier,str) or not re.fullmatch(r'[a-zA-Z0-9_-]+',identifier) or identifier in table:
            raise ValueError('invalid or duplicate asset ID')
        table[identifier] = item
        if 'layers' in item:
            if set(item)-{'id','layers','w','h'}:
                raise ValueError('no external precompositions')
            continue
        prefix,name = item.get('u',''),item.get('p')
        if (not isinstance(prefix,str) or not isinstance(name,str) or item.get('e',0)!=0 or
                (prefix and not prefix.endswith('/')) or not name.lower().endswith('.png')):
            raise ValueError('only relative local PNG assets are supported')
        src = media.asset(path.parent,prefix+name)
        staged = f'asset-{index}.png'
        media.png(src, public/staged)
        item.update(p=staged,u='',e=0)
    completed = set()
    def layers(items: list, stack: set[str]) -> None:
        if not isinstance(items,list) or not items or len(items)>256 or len(stack)>8:
            raise ValueError('missing or oversized layer list')
        for layer in items:
            if not isinstance(layer,dict) or set(layer)-LAYER_FIELDS or layer.get('ty') not in (0,2,4):
                raise ValueError('only precomposition, image and shape layers supported')
            check_tree(layer)
            if not isinstance(layer.get('ks'),dict) or any(type(layer.get(k)) not in (int,float) for k in ('ip','op')):
                raise ValueError('missing Lottie transform or timing')
            if layer['ty']==4:
                if not isinstance(layer.get('shapes'),list) or not layer['shapes'] or 'refId' in layer:
                    raise ValueError('invalid Lottie shape layer')
                continue
            key = layer.get('refId')
            if not isinstance(key,str) or key not in table or key in stack or ('layers' in table[key])!=(layer['ty']==0):
                raise ValueError('invalid or recursive Lottie reference')
            if layer['ty']==0 and key not in completed:
                layers(table[key]['layers'],stack|{key})
                completed.add(key)
    layers(data.get('layers'),set())
    for key,item in table.items():
        if 'layers' in item and key not in completed:
            layers(item['layers'],{key})
    (public/'motion.json').write_text(json.dumps(data,allow_nan=False),encoding='utf-8')
    return dict(kind='lottie',src='motion.json')


def install(path: Path, trusted: bool, root: Path, work: Path) -> Path:
    # Lint obvious mistakes only. This is arbitrary code, not a sandbox.
    if not trusted or path.is_symlink() or not path.is_file() or path.suffix.lower()!='.tsx':
        raise ValueError('review a local TSX default export and explicitly grant --trust-custom-layer')
    source = path.read_text(encoding='utf-8')
    if not re.search(r'\bexport\s+default\b',source):
        raise ValueError('custom TSX must supply a default export')
    if re.search(r'\b(?:fetch|XMLHttpRequest|WebSocket|Audio|Date|setInterval|setTimeout|requestAnimationFrame|eval|require)\b|\b(?:performance\.now|Math\.random)|import\s*\(|https?://|<audio\b',source):
        raise ValueError('use frame-driven TSX without clocks, network, audio, dynamic imports or unseeded randomness')
    src = shutil.copytree(root/'src',work/'src')
    (src/'custom/UserLayer.tsx').write_text(source,encoding='utf-8')
    return src/'index.ts'
