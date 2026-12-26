import sys,numpy as np
from PIL import Image,ImageDraw
def load(f,expo=1.0):
    a=np.fromfile(f,'f4');n=int((a.size//4)**.5);a=a.reshape(n,n,4)
    c=a[...,:3]*expo; c=np.where(c<.7,c,.7+.3*np.tanh((c-.7)/.3))   # premultiplied linear, soft shoulder
    return np.dstack([c,a[...,3]])
def down(a,k): n=a.shape[0]//k; return a.reshape(n,k,n,k,4).mean((1,3))
def png(a):
    al=np.clip(a[...,3:],0,1);c=np.clip(a[...,:3]/np.maximum(al,1e-4),0,1)
    s=np.where(c<=.0031308,c*12.92,1.055*c**(1/2.4)-.055)
    return Image.fromarray((np.dstack([s,al])*255+.5).astype('u1'),'RGBA')
