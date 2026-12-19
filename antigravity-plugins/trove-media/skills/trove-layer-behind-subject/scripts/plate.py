"""Lens and noise matching on the insert only. RGB amplitudes are in 8-bit units."""
from argparse import Namespace

import cv2
import numpy as np


def measure(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    # Select flat patches by low-frequency structure, not residual amplitude.
    # The high-pass kernel's L2 norm corrects the variance for white noise.
    proxy = rgb.astype(np.float32)
    low = cv2.GaussianBlur(proxy,(9,9),2)
    luma = cv2.cvtColor(low,cv2.COLOR_RGB2GRAY)
    region = np.ones((7,7),np.uint8)
    contrast = cv2.dilate(luma,region)-cv2.erode(luma,region)
    valid = cv2.dilate(alpha,region)==0
    valid[:4] = valid[-4:] = False
    valid[:,:4] = valid[:,-4:] = False
    if valid.sum()<128:
        return np.zeros(3,np.float32)
    flat = valid & (contrast<=min(10,np.percentile(contrast[valid],40)))
    if flat.sum()<64:
        return np.zeros(3,np.float32)
    kernel = np.full((3,3),-1/9,np.float32)
    kernel[1,1] += 1
    return cv2.filter2D(proxy,-1,kernel)[flat].std(axis=0)/np.linalg.norm(kernel)


def match(rgba: np.ndarray, rgb: np.ndarray, matte: np.ndarray, a: Namespace, i: int) -> np.ndarray:
    if a.plate_match=='off':
        return rgba
    h,w = matte.shape
    sigma = 1.1*h/2160 if a.layer_blur is None else a.layer_blur
    alpha = rgba[:,:,3].astype(np.float32)/255
    noise = measure(rgb,alpha) if a.grain=='auto' else a.grain
    image = rgba.astype(np.float32)/255
    image[:,:,:3] *= alpha[:,:,None]
    if sigma:
        image = cv2.GaussianBlur(image,(0,0),sigma,borderType=cv2.BORDER_CONSTANT)
    if a.bloom:
        bright = image*np.clip((image[:,:,:3].max(axis=2,keepdims=True)-.7)/.3,0,1)
        small = cv2.resize(bright,(max(1,w//4),max(1,h//4)),interpolation=cv2.INTER_AREA)
        halo = cv2.resize(cv2.GaussianBlur(small,(0,0),max(.5,h/720)),(w,h))
        image += halo*np.minimum(a.bloom,1)*(1-image[:,:,3:])
    if a.shading:
        edge = cv2.GaussianBlur(matte,(0,0),max(2,h/60))
        image[:,:,:3] *= 1-.35*edge[:,:,None]
    coverage = image[:,:,3:]
    if np.any(noise):
        rng = np.random.default_rng([a.seed % (1<<64),i])
        image[:,:,:3] += rng.standard_normal(rgb.shape,dtype=np.float32)*(noise/255)*coverage
    image[:,:,:3] /= np.maximum(coverage,1e-8)
    return np.rint(image*255).clip(0,255).astype(np.uint8)
