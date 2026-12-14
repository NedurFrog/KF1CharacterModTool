import struct
class R:
    def __init__(s,b,p=0): s.b=b; s.p=p
    def u8(s): v=s.b[s.p]; s.p+=1; return v
    def i32(s): v=struct.unpack_from('<i',s.b,s.p)[0]; s.p+=4; return v
    def u32(s): v=struct.unpack_from('<I',s.b,s.p)[0]; s.p+=4; return v
    def u16(s): v=struct.unpack_from('<H',s.b,s.p)[0]; s.p+=2; return v
    def ci(s):
        b0=s.u8(); neg=b0&0x80; v=b0&0x3f
        if b0&0x40:
            sh=6
            while True:
                b=s.u8(); v|=(b&0x7f)<<sh; sh+=7
                if not b&0x80: break
        return -v if neg else v
    def bytes(s,n): v=s.b[s.p:s.p+n]; s.p+=n; return v
def load(path):
    b=open(path,'rb').read(); r=R(b)
    h={}
    h['tag']=hex(r.u32()); h['ver']=r.u16(); h['lic']=r.u16(); h['flags']=hex(r.u32())
    h['ncount'],h['noff'],h['ecount'],h['eoff'],h['icount'],h['ioff']=[r.i32() for _ in range(6)]
    h['guid']=r.bytes(16).hex(); gc=r.i32(); h['gens']=[(r.i32(),r.i32()) for _ in range(gc)]
    h['hdr_end']=r.p
    r.p=h['noff']; names=[]
    for _ in range(h['ncount']):
        l=r.ci(); s=r.bytes(l)[:-1].decode('latin1'); fl=r.u32(); names.append((s,fl))
    r.p=h['ioff']; imps=[]
    for _ in range(h['icount']):
        imps.append(dict(cpkg=r.ci(),cls=r.ci(),outer=r.i32(),name=r.ci()))
    r.p=h['eoff']; exps=[]
    for _ in range(h['ecount']):
        e=dict(cls=r.ci(),sup=r.ci(),outer=r.i32(),name=r.ci(),flags=r.u32(),size=r.ci())
        e['off']=r.ci() if e['size']>0 else 0
        exps.append(e)
    return b,h,names,imps,exps
