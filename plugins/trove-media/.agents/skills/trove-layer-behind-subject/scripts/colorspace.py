"""Native encoded-signal Y'CbCr holdout. Only the inserted RGB crosses transfers."""
from __future__ import annotations

import cv2
import numpy as np


def layout(info: dict) -> tuple[int,int,int,int]:
    h, w = info['video']['height'], info['video']['width']
    return h, w, h//2 if info['chroma']=='420' else h, w if info['chroma']=='444' else w//2


def size(info: dict) -> int:
    h,w,ch,cw = layout(info)
    return (h*w + 2*ch*cw) * (2 if info['depth']==10 else 1)


def planes(raw: bytes, info: dict) -> tuple[np.ndarray,...]:
    h,w,ch,cw = layout(info)
    data = np.frombuffer(raw, dtype='<u2' if info['depth']==10 else 'u1')
    return data[:h*w].reshape(h,w), *data[h*w:].reshape(2,ch,cw)


def ranges(info: dict) -> tuple[int,int,int,int]:
    shift = 1 << (info['depth']-8)
    maximum = 256*shift-1
    if info['video']['color_range']=='pc':
        return 0, maximum, maximum, 128*shift
    return 16*shift, 219*shift, 224*shift, 128*shift


def coefficients(info: dict) -> tuple[float,float]:
    return {'bt709':(.2126,.0722),'bt2020nc':(.2627,.0593)}.get(info['video']['color_space'],(.299,.114))


def graphics(rgb: np.ndarray, transfer: str) -> np.ndarray:
    if transfer not in ('arib-std-b67','smpte2084'):
        return rgb
    linear = np.where(rgb <= .04045, rgb/12.92, ((rgb+.055)/1.055)**2.4)
    wide = cv2.transform(linear,np.float32([[.627404,.329283,.043313],[.069097,.919540,.011363],[.016391,.088013,.895596]]))
    if transfer=='smpte2084':
        v = (wide * .0203)**(2610/16384)
        return ((3424/4096 + (2413/128)*v)/(1+(2392/128)*v))**(2523/32)
    # Inverse OOTF for a nominal 1000-nit display (BT.2100 system gamma 1.2).
    luma = wide @ np.float32([.2627,.678,.0593])
    scene = wide * (.203**(1/1.2) * np.maximum(luma,1e-8)**(1/1.2-1))[...,None]
    return np.where(scene <= 1/12,np.sqrt(3*scene),.17883277*np.log(np.maximum(12*scene-.28466892,1e-8))+.55991073)


def upright(raw: bytes, info: dict) -> np.ndarray:
    """Display proxy for tracking/measurement only; never the encoded base."""
    y,u,v = planes(raw,info)
    black,span,cc,neutral = ranges(info)
    kr,kb = coefficients(info)
    luma = (y.astype(np.float32)-black)/span
    cb,cr = ((cv2.resize(c.astype(np.float32),y.shape[::-1])-neutral)/cc for c in (u,v))
    r,b = luma+2*(1-kr)*cr, luma+2*(1-kb)*cb
    g = (luma-kr*r-kb*b)/(1-kr-kb)
    rgb = np.rot90(np.dstack((r,g,b)),info['rotation']//90)
    if rgb.shape[:2] != (info['height'],info['width']):
        rgb = cv2.resize(rgb,(info['width'],info['height']))
    return np.ascontiguousarray(np.rint(rgb*255).clip(0,255),dtype=np.uint8)


def reduce_chroma(field: np.ndarray, info: dict) -> np.ndarray:
    h,w,ch,cw = layout(info)
    if (h,w)==(ch,cw):
        return field
    # A box centered on a cosited sample has half coverage at each outer tap.
    loc = info['video'].get('chroma_location','left')
    if loc in ('left','topleft','bottomleft'):
        field = cv2.filter2D(field,-1,np.float32([[.5,.5]]),borderType=cv2.BORDER_REPLICATE)
    if h!=ch and loc in ('top','topleft','bottom','bottomleft'):
        anchor = (0,1 if loc.startswith('top') else 0)
        field = cv2.filter2D(field,-1,np.float32([[.5],[.5]]),anchor=anchor,borderType=cv2.BORDER_REPLICATE)
    return cv2.resize(field,(cw,ch),interpolation=cv2.INTER_AREA)


def blend(raw: bytes, info: dict, rgba: np.ndarray, matte: np.ndarray, shadow: bool=False) -> bytes:
    if (rgba.shape != (info['height'],info['width'],4) or rgba.dtype!=np.uint8 or
            matte.shape!=rgba.shape[:2] or not np.isfinite(matte).all() or matte.min()<0 or matte.max()>1):
        raise ValueError('expected upright RGBA8 and a matching unit holdout')
    alpha = (1-matte)*(rgba[:,:,3].astype(np.float32)/255)
    if not alpha.any():
        return raw
    rgb = rgba[:,:,:3].astype(np.float32)/255
    if shadow:
        shade = cv2.GaussianBlur(matte,(0,0),max(1,info['height']/180))
        rgb *= (1-.45*shade[:,:,None])
    rgb = graphics(rgb,info['video']['color_transfer'])
    kr,kb = coefficients(info)
    y = rgb @ np.float32([kr,1-kr-kb,kb])
    black,span,cc,neutral = ranges(info)
    values = (black+span*y, neutral+cc*(rgb[:,:,2]-y)/(2-2*kb), neutral+cc*(rgb[:,:,0]-y)/(2-2*kr))
    h,w,_,_ = layout(info)
    def coded(field: np.ndarray) -> np.ndarray:
        result = np.rot90(field,-info['rotation']//90)
        return result if result.shape==(h,w) else cv2.resize(result,(w,h),interpolation=cv2.INTER_AREA)
    full = coded(alpha)
    sub = reduce_chroma(full,info)
    result = bytearray()
    for j,(base,value) in enumerate(zip(planes(raw,info),values,strict=True)):
        weight = sub if j else full
        layer = coded(alpha*value)
        if j:
            layer = reduce_chroma(layer,info)
        top = black+(cc if j else span)
        mixed = np.rint(base*(1-weight)+layer).clip(black,top)
        result.extend(np.where(weight>0,mixed,base).astype(base.dtype).tobytes())
    return bytes(result)
