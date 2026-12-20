// SPDX-License-Identifier: Apache-2.0
// Calls whose argument order or data layout differs from Rattle's Linux model.
// The compiler emits the other calls directly. This section has no external
// dependencies. The seventh AAPCS64 argument is the model's syscall number.
#include "syscall.h"

// O_DIRECT / O_LARGEFILE and O_DIRECTORY / O_NOFOLLOW exchange places.
INLINE U flags(U x) {
    return (x & ~0x3c000UL) | ((x & 0xc000UL)<<2) | ((x & 0x30000UL)>>2);
}
INLINE S stat_result(S status, U output) {
    // Linux wrote its 128-byte arm64 stat directly to the user's buffer.
    if (status) return status;
    U *q=(U*)output;
    W *w=(W*)output;
    W mode=w[4], links=w[5], uid=w[6], gid=w[7], blksize=w[14];
    U rdev=q[4];
    q[2]=links; w[6]=mode; w[7]=uid; q[4]=gid; q[5]=rdev;
    q[7]=blksize; q[15]=q[16]=q[17]=0;
    return 0;
}

struct Event { W events; U data; };
struct __attribute__((packed)) PackedEvent { W events; U data; };
INLINE S wait_events(U nr,U a,U b,U c,U d,U e,U f) {
    S count=(int)c;
    if (count<=0 || count>0x7fffffff/(S)sizeof(struct Event)) return -EINVAL;
    if (!b) return -EFAULT;
    struct Event *temp=(struct Event*)map(count*sizeof(struct Event));
    if (!temp) return -12;
    S result=trap(nr,a,(U)temp,c,d,e,f);
    struct PackedEvent *out=(struct PackedEvent*)b;
    for (S i=0; i<result; i++) {
        out[i].events=temp[i].events;
        out[i].data=temp[i].data;
    }
    SC2(215,temp,count*sizeof(struct Event));
    return result;
}

S linux_compat(U a,U b,U c,U d,U e,U f,U nr) {
    switch (nr) {
    case 2: return SC4(56,AT_FDCWD,a,flags(b),c);
    case 257: return SC4(56,a,b,flags(c),d);
    case 437: {
        // struct open_how is extensible. Leave length and unknown bytes
        // for the kernel to validate, including its actual page limit.
        if (d<24 || !c || d>65536) return SC4(437,a,b,c,d);
        const U *how=(const U*)c;
        U translated[3]={flags(how[0]),how[1],how[2]};
        if (d==24) return SC4(437,a,b,translated,d);
        U copy=map(d);
        if (!copy) return -12;
        ((U*)copy)[0]=translated[0];
        for (U i=8; i<d; i++) ((Byte*)copy)[i]=((const Byte*)how)[i];
        S result=SC4(437,a,b,copy,d);
        SC2(215,copy,d);
        return result;
    }
    case 33: // dup2(fd,fd) checks the descriptor without changing its flags.
        if ((W)a==(W)b) {
            S ok=SC3(25,a,1,0);
            return ok<0 ? ok : (S)(W)b;
        }
        return SC3(24,a,b,0);
    case 4: case 6: return stat_result(SC4(79,AT_FDCWD,a,b,nr==6 ? NOFOLLOW:0),b);
    case 5: return stat_result(SC2(80,a,b),b);
    case 262: return stat_result(SC4(79,a,b,c,d),c);
    case 21: return SC3(48,AT_FDCWD,a,b);
    case 89: return SC4(78,AT_FDCWD,a,b,c);
    case 78: { // getdents64 carries d_type before the name; old getdents has it last.
        S n=SC3(61,a,b,c);
        for (S i=0; i<n;) {
            Byte *p=(Byte*)b+i;
            U len=(U)p[16]+256*(U)p[17];
            if (len<20 || len>(U)(n-i)) return -5;
            Byte type=p[18];
            for (U j=18;j+1<len;++j) p[j]=p[j+1];
            p[len-1]=type;
            i+=len;
        }
        return n;
    }
    case 82: return SC4(38,AT_FDCWD,a,AT_FDCWD,b);
    case 87: case 84: return SC3(35,AT_FDCWD,a,nr==84 ? REMOVEDIR:0);
    case 83: return SC3(34,AT_FDCWD,a,b);
    case 86: return SC5(37,AT_FDCWD,a,AT_FDCWD,b,0);
    case 88: return SC3(36,a,AT_FDCWD,b);
    case 133: return SC4(33,AT_FDCWD,a,b,c);
    case 90: return SC3(53,AT_FDCWD,a,b);
    case 92: case 94: return SC5(54,AT_FDCWD,a,b,c,nr==94 ? NOFOLLOW:0);
    case 132: case 235: case 261: { // utime, utimes, futimesat
        U *ptr=(U*)(nr==261 ? c:b);
        U times[4];
        if (ptr) {
            times[0]=ptr[0]; times[1]=0; times[2]=ptr[1]; times[3]=0;
            if (nr!=132) {
                if (ptr[1]>=1000000 || ptr[3]>=1000000) return -EINVAL;
                times[1]=ptr[1]*1000; times[2]=ptr[2]; times[3]=ptr[3]*1000;
            }
        }
        return SC4(88,nr==261 ? a:(U)AT_FDCWD,nr==261 ? b:a,ptr ? times:0,0);
    }
    case 22: return SC2(59,a,0);
    case 284: return SC2(19,a,0);
    case 213: return (int)a>0 ? SC1(20,0) : -EINVAL;
    case 253: return SC1(26,0);
    case 232: return wait_events(22,a,b,c,d,0,8);
    case 281: return wait_events(22,a,b,c,d,e,f);
    case 441: return wait_events(441,a,b,c,d,e,f);
    case 233: {
        if (b==2 || !d) return SC4(21,a,b,c,d);
        const struct PackedEvent *in=(const struct PackedEvent*)d;
        struct Event ev={in->events,in->data};
        return SC4(21,a,b,c,&ev);
    }
    case 201: {
        U time[2];
        S result=SC2(113,0,time);
        if (result<0) return result;
        if (a) *(U*)a=time[0];
        return time[0];
    }
    case 111: return SC1(155,0);
    case 72: {
        S answer=SC3(25,a,b,b==4 ? flags(c):c);
        return b==3 && answer>=0 ? (S)flags(answer):answer;
    }
    case 7: {
        int ms=(int)c;
        U timeout[2]={(W)ms/1000,((W)ms%1000)*1000000};
        return SC5(73,a,b,ms<0 ? 0:timeout,0,8);
    }
    case 23: {
        S *tv=(S*)e, ts[2];
        if (tv) {
            if (tv[0]<0 || (U)tv[1]>=1000000) return -EINVAL;
            ts[0]=tv[0]; ts[1]=tv[1]*1000;
        }
        S result=trap(72,a,b,c,d,tv ? (U)ts:0,0);
        if (tv && (result>=0 || result==-4)) { tv[0]=ts[0]; tv[1]=ts[1]/1000; }
        return result;
    }
    }
    return -ENOSYS;
}
