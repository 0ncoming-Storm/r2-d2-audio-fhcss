/* GF(256) arithmetic for the shortened Reed-Solomon code.
   Primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D), alpha = 2. */
#include <stdint.h>

static uint8_t gf_exp[512];
static uint8_t gf_log[256];
static int gf_ready = 0;

static void gf_init(void) {
    if (gf_ready) {
        return;
    }
    int x = 1;
    for (int i = 0; i < 255; ++i) {
        gf_exp[i] = (uint8_t)x;
        gf_log[x] = (uint8_t)i;
        x <<= 1;
        if (x & 0x100) {
            x ^= 0x11D;
        }
    }
    for (int i = 255; i < 510; ++i) {
        gf_exp[i] = gf_exp[i - 255];
    }
    gf_ready = 1;
}

uint8_t fhcss_gf_mul(uint8_t a, uint8_t b) {
    gf_init();
    if (a == 0 || b == 0) {
        return 0;
    }
    return gf_exp[(int)gf_log[a] + (int)gf_log[b]];
}

uint8_t fhcss_gf_inv(uint8_t a) {
    gf_init();
    if (a == 0) {
        return 0;
    }
    return gf_exp[255 - (int)gf_log[a]];
}

uint8_t fhcss_gf_alpha(int e) {
    gf_init();
    e %= 255;
    if (e < 0) {
        e += 255;
    }
    return gf_exp[e];
}
