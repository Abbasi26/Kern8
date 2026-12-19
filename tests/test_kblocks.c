/* Encode known weights independently, then check every scalar and dot product.
   Dyadic inputs keep all partial sums exactly representable. */
#include "lite.h"
#include <assert.h>
#include <stdio.h>
enum { ROWS=259, COLS=512 };
static void encode(unsigned char *p,float *out,unsigned type,unsigned seed) {
    if (type==12) {
        p[1]=0x38;p[3]=0x34;
        for (unsigned g=0;g<8;++g) {
            unsigned d=(seed+17*g)%64,m=(seed*3+29*g)%64;
            if (g<4) {p[4+g]=(unsigned char)d;p[8+g]=(unsigned char)m;}
            else {
                p[g]|=(unsigned char)((d>>4)<<6);
                p[g+4]|=(unsigned char)((m>>4)<<6);
                p[g+8]=(unsigned char)((d&15)|(m<<4));
            }
            for (unsigned i=0;i<32;++i) {
                unsigned v=(seed+i*7+g*3)%16;
                p[16+(g/2)*32+i]|=(unsigned char)(v<<(4*(g%2)));
                out[32*g+i]=0.5f*d*v-0.25f*m;
            }
        }
    } else {
        p[209]=0x30;
        for (unsigned i=0;i<256;++i) {
            int scale=(int)((seed+i/16*37)%256)-128;
            unsigned v=(seed*5+13*i+i/32)%64;
            p[192+i/16]=(unsigned char)scale;
            p[i/128*64+i%64]|=(unsigned char)((v&15)<<(i/64%2*4));
            p[128+i/128*32+i%32]|=(unsigned char)((v>>4)<<(i/32%4*2));
            out[i]=0.125f*scale*((int)v-32);
        }
    }
}
int main(void) {
    struct team *t=lite_team(4);
    assert(t);
    for (unsigned type=12;type<=14;type+=2) {
        unsigned bytes=type==12?144:210;
        unsigned char *buf=calloc(ROWS,2*bytes);
        assert(buf);
        matrix w={buf,COLS,ROWS,type,2*bytes,NULL};
        float x[COLS],expected[ROWS]={0},got[ROWS];
        for (unsigned i=0;i<COLS;++i) x[i]=(float)((int)(i%7)-3);
        for (unsigned r=0;r<ROWS;++r) {
            float values[COLS],expanded[COLS];
            for (unsigned j=0;j<2;++j)
                encode(buf+(2*r+j)*bytes,values+j*256,type,r+97*j);
            lite_expand(&w,r,expanded);
            for (unsigned i=0;i<COLS;++i) {
                assert(expanded[i]==values[i]);
                expected[r]+=values[i]*x[i];
            }
        }
        for (unsigned n=0;n<40;++n) {
            memset(got,0xff,sizeof got);
            lite_project(n?t:NULL,&w,x,got);
            for (unsigned i=0;i<ROWS;++i) assert(got[i]==expected[i]);
        }
        free(buf);
    }
    lite_join(t);
    puts("K-blocks and parallel projections OK");
}
