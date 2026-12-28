//! Pure software `java.lang.Math` transcendental helpers.
//!
//! The kernel target runs without SSE and with soft-float, so this module
//! computes `exp`, `log`, `log10`, `pow`, trigonometry, inverse trigonometry,
//! hyperbolic functions, `expm1`, `log1p`, `cbrt` and `hypot` from IEEE-754
//! bit patterns plus basic soft-float arithmetic. No libm or hardware math
//! instructions are used. Double-double intermediate values give about 106
//! bits of precision before the final rounding to `f64`.

#[derive(Clone, Copy)]
struct Dd {
    hi: f64,
    lo: f64,
}

const SPLIT: f64 = 134217729.0; // 2^27 + 1 for Dekker splitting

const PI: Dd = Dd {
    hi: 3.141592653589793,
    lo: 1.2246467991473532e-16,
};
const PI_2: Dd = Dd {
    hi: 1.5707963267948966,
    lo: 6.123233995736766e-17,
};
const PI_4: Dd = Dd {
    hi: 0.7853981633974483,
    lo: 3.061616997868383e-17,
};
const TWO_OVER_PI: Dd = Dd {
    hi: 0.6366197723675814,
    lo: -3.935735335036497e-17,
};
const LN2: Dd = Dd {
    hi: 0.6931471805599453,
    lo: 2.3190468138462996e-17,
};
const INV_LN2: f64 = 1.4426950408889634;
const LN10: Dd = Dd {
    hi: 2.302585092994046,
    lo: -2.1707562233822494e-16,
};
const INV_LN10: Dd = Dd {
    hi: 0.4342944819032518,
    lo: 1.098319650216765e-17,
};
const SQRT2: f64 = 1.4142135623730951;
const ONE_THIRD: Dd = Dd {
    hi: 0.3333333333333333,
    lo: 1.850371707708594e-17,
};

fn dd(value: f64) -> Dd {
    Dd { hi: value, lo: 0.0 }
}

fn two_sum(a: f64, b: f64) -> Dd {
    let s = a + b;
    let bb = s - a;
    let err = (a - (s - bb)) + (b - bb);
    Dd { hi: s, lo: err }
}

fn quick_two_sum(a: f64, b: f64) -> Dd {
    let s = a + b;
    let e = b - (s - a);
    Dd { hi: s, lo: e }
}

fn two_prod(a: f64, b: f64) -> Dd {
    let p = a * b;
    let ca = SPLIT * a;
    let ah = ca - (ca - a);
    let al = a - ah;
    let cb = SPLIT * b;
    let bh = cb - (cb - b);
    let bl = b - bh;
    let err = ((ah * bh - p) + ah * bl + al * bh) + al * bl;
    Dd { hi: p, lo: err }
}

fn dd_add(a: Dd, b: Dd) -> Dd {
    let s = two_sum(a.hi, b.hi);
    let lo = s.lo + (a.lo + b.lo);
    quick_two_sum(s.hi, lo)
}

fn dd_sub(a: Dd, b: Dd) -> Dd {
    dd_add(a, Dd { hi: -b.hi, lo: -b.lo })
}

fn dd_neg(a: Dd) -> Dd {
    Dd { hi: -a.hi, lo: -a.lo }
}

fn dd_mul(a: Dd, b: Dd) -> Dd {
    let p = two_prod(a.hi, b.hi);
    let lo = p.lo + (a.hi * b.lo + a.lo * b.hi);
    quick_two_sum(p.hi, lo)
}

fn dd_mul_f(a: Dd, b: f64) -> Dd {
    let p = two_prod(a.hi, b);
    let lo = p.lo + a.lo * b;
    quick_two_sum(p.hi, lo)
}

fn dd_div(a: Dd, b: Dd) -> Dd {
    let q1 = a.hi / b.hi;
    let product = dd_mul_f(b, q1);
    let remainder = dd_sub(a, product);
    let q2 = remainder.hi / b.hi;
    quick_two_sum(q1, q2)
}

fn dd_div_f(a: Dd, b: f64) -> Dd {
    dd_div(a, dd(b))
}

fn dd_sqrt(a: Dd) -> Dd {
    if a.hi <= 0.0 {
        return Dd { hi: 0.0, lo: 0.0 };
    }
    let x = java_sqrt_f64(a.hi) as f64;
    let root = dd(x);
    // One Newton step doubles the 53-bit hardware-free sqrt result to
    // double-double precision.
    let quotient = dd_div(a, root);
    dd_mul_f(dd_add(root, quotient), 0.5)
}

fn dd_to_f64(a: Dd) -> f64 {
    a.hi + a.lo
}

fn scale_pow2(value: f64, mut exponent: i32) -> f64 {
    let mut v = value;
    while exponent > 1023 {
        v *= f64::from_bits(2046u64 << 52);
        exponent -= 1023;
        if !v.is_finite() {
            return v;
        }
    }
    while exponent < -1022 {
        v *= f64::from_bits(1u64 << 52);
        exponent += 1022;
        if v == 0.0 {
            return v;
        }
    }
    if exponent != 0 {
        v *= f64::from_bits(((1023 + exponent) as u64) << 52);
    }
    v
}

fn dd_scale_pow2(a: Dd, exponent: i32) -> Dd {
    Dd {
        hi: scale_pow2(a.hi, exponent),
        lo: scale_pow2(a.lo, exponent),
    }
}

fn round_to_i64(value: f64) -> i64 {
    if value >= 0.0 {
        (value + 0.5) as i64
    } else {
        (value - 0.5) as i64
    }
}

fn round_to_i32(value: f64) -> i32 {
    if value >= 0.0 {
        (value + 0.5) as i32
    } else {
        (value - 0.5) as i32
    }
}

fn is_integer(value: f64) -> bool {
    if !value.is_finite() {
        return false;
    }
    let magnitude = if value < 0.0 { -value } else { value };
    if magnitude >= 4503599627370496.0 {
        return true;
    }
    magnitude == (magnitude as u64 as f64)
}

fn is_odd_integer(value: f64) -> bool {
    if !is_integer(value) || value.abs() >= 9007199254740992.0 {
        return false;
    }
    (value.abs() as u64) & 1 == 1
}

/// Java `Math.sqrt(double)` with exact integer rounding, copied from the
/// Dalvik bridge so this module stays independent.
fn java_sqrt_f64(value: f64) -> f64 {
    let bits = value.to_bits();
    let sign = bits >> 63;
    let exp_field = ((bits >> 52) & 0x7ff) as u32;
    let frac = bits & 0x000f_ffff_ffff_ffff;
    if exp_field == 0x7ff {
        if frac != 0 {
            return f64::NAN;
        }
        return f64::INFINITY;
    }
    if sign != 0 {
        if exp_field == 0 && frac == 0 {
            return -0.0;
        }
        return f64::NAN;
    }
    if exp_field == 0 && frac == 0 {
        return 0.0;
    }
    let mut m: u64;
    let mut e: i32;
    if exp_field == 0 {
        m = frac;
        e = -1074;
    } else {
        m = (1u64 << 52) | frac;
        e = exp_field as i32 - 1023 - 52;
    }
    if (e & 1) != 0 {
        m <<= 1;
        e -= 1;
    }
    let nbits = 64 - m.leading_zeros();
    let lm = (nbits + 1) / 2;
    let k = (56 - lm) as i32;
    let input = (m as u128) << ((2 * k) as u32);
    // Exact floor square root of the 128-bit value.
    let mut n = input;
    let mut result = 0u128;
    let mut bit = 1u128 << 126;
    while bit > n {
        bit >>= 2;
    }
    while bit != 0 {
        if n >= result + bit {
            n -= result + bit;
            result = (result >> 1) + bit;
        } else {
            result >>= 1;
        }
        bit >>= 2;
    }
    let mut c = result >> 3;
    let midpoint = 2 * c + 1;
    let threshold = midpoint * midpoint << 4;
    if input > threshold || (input == threshold && (c & 1) != 0) {
        c += 1;
        if c == (1u128 << 53) {
            c >>= 1;
            e += 2;
        }
    }
    let unbiased = e / 2 - k + 55;
    let biased = (unbiased + 1023) as u64;
    let out = (biased << 52) | ((c as u64) & 0x000f_ffff_ffff_ffff);
    f64::from_bits(out)
}

fn exp_series(r: Dd) -> Dd {
    let mut sum = dd(1.0);
    let mut term = dd(1.0);
    for n in 1..=26 {
        term = dd_div_f(dd_mul(term, r), n as f64);
        sum = dd_add(sum, term);
    }
    sum
}

fn exp_dd(z: Dd) -> Dd {
    let k = round_to_i32(z.hi * INV_LN2);
    let kf = dd(k as f64);
    let r = dd_sub(z, dd_mul(LN2, kf));
    let small = exp_series(r);
    dd_scale_pow2(small, k)
}

/// Java `Math.exp(double)`.
pub fn exp(x: f64) -> f64 {
    if x.is_nan() {
        return f64::NAN;
    }
    if x == f64::INFINITY {
        return f64::INFINITY;
    }
    if x == f64::NEG_INFINITY {
        return 0.0;
    }
    if x > 709.782712893384 {
        return f64::INFINITY;
    }
    if x < -745.1332191019412 {
        return 0.0;
    }
    dd_to_f64(exp_dd(dd(x)))
}

fn log_mantissa(m: f64) -> Dd {
    // atanh series with u = (m - 1) / (m + 1), |u| <= 0.1716.
    let numerator = dd(m - 1.0);
    let denominator = dd(m + 1.0);
    let u = dd_div(numerator, denominator);
    let u2 = dd_mul(u, u);
    let mut power = u;
    let mut sum = u;
    for k in 1..=22 {
        power = dd_mul(power, u2);
        let term = dd_div_f(power, (2 * k + 1) as f64);
        sum = dd_add(sum, term);
    }
    dd_mul_f(sum, 2.0)
}

fn log_dd(x: f64) -> Dd {
    let mut bits = x.to_bits();
    let mut exponent = ((bits >> 52) & 0x7ff) as i32 - 1023;
    if exponent == -1023 {
        // Subnormal input: scale up by 2^64 and re-read the exponent.
        let scaled = x * f64::from_bits((1023 + 64) << 52);
        bits = scaled.to_bits();
        exponent = ((bits >> 52) & 0x7ff) as i32 - 1023 - 64;
    }
    let frac = bits & 0x000f_ffff_ffff_ffff;
    let mut m = f64::from_bits((1023u64 << 52) | frac);
    let mut e = exponent;
    if m > SQRT2 {
        m *= 0.5;
        e += 1;
    }
    let mantissa = log_mantissa(m);
    dd_add(mantissa, dd_mul(LN2, dd(e as f64)))
}

/// Java `Math.log(double)`.
pub fn log(x: f64) -> f64 {
    if x.is_nan() || x < 0.0 {
        return f64::NAN;
    }
    if x == 0.0 {
        return f64::NEG_INFINITY;
    }
    if x == f64::INFINITY {
        return f64::INFINITY;
    }
    if x == 1.0 {
        return 0.0;
    }
    dd_to_f64(log_dd(x))
}

/// Java `Math.log10(double)`.
pub fn log10(x: f64) -> f64 {
    if x.is_nan() || x < 0.0 {
        return f64::NAN;
    }
    if x == 0.0 {
        return f64::NEG_INFINITY;
    }
    if x == f64::INFINITY {
        return f64::INFINITY;
    }
    if x == 1.0 {
        return 0.0;
    }
    if x == 10.0 {
        return 1.0;
    }
    if x == 100.0 {
        return 2.0;
    }
    if x == 1000.0 {
        return 3.0;
    }
    dd_to_f64(dd_mul(log_dd(x), INV_LN10))
}

/// Java `Math.pow(double, double)`.
pub fn pow(x: f64, y: f64) -> f64 {
    if y == 0.0 {
        return 1.0;
    }
    if y == 1.0 {
        return x;
    }
    if y.is_nan() || x.is_nan() {
        return f64::NAN;
    }
    if y.is_infinite() {
        let abs_x = if x < 0.0 { -x } else { x };
        if abs_x == 1.0 {
            return f64::NAN;
        }
        if y > 0.0 {
            return if abs_x > 1.0 { f64::INFINITY } else { 0.0 };
        }
        return if abs_x > 1.0 { 0.0 } else { f64::INFINITY };
    }
    if x == 0.0 {
        let odd = is_odd_integer(y);
        let negative = x.is_sign_negative() && odd;
        if y > 0.0 {
            return if negative { -0.0 } else { 0.0 };
        }
        return if negative {
            f64::NEG_INFINITY
        } else {
            f64::INFINITY
        };
    }
    if x.is_infinite() {
        let odd = is_odd_integer(y);
        let negative = x < 0.0 && odd;
        if y > 0.0 {
            return if negative {
                f64::NEG_INFINITY
            } else {
                f64::INFINITY
            };
        }
        return if negative { -0.0 } else { 0.0 };
    }
    let negative_base = x < 0.0;
    if negative_base && !is_integer(y) {
        return f64::NAN;
    }
    let odd = negative_base && is_odd_integer(y);
    let abs_x = if negative_base { -x } else { x };
    let log_x = log_dd(abs_x);
    let product = dd_mul(log_x, dd(y));
    let result = if product.hi > 709.782712893384 {
        f64::INFINITY
    } else if product.hi < -745.1332191019412 {
        0.0
    } else {
        dd_to_f64(exp_dd(product))
    };
    if odd {
        -result
    } else {
        result
    }
}

fn sin_series(r: Dd) -> Dd {
    let r2 = dd_mul(r, r);
    let mut term = r;
    let mut sum = r;
    for k in 1..=18 {
        term = dd_mul(term, r2);
        let divisor = ((2 * k) * (2 * k + 1)) as f64;
        term = dd_div_f(term, divisor);
        sum = if k % 2 == 1 {
            dd_sub(sum, term)
        } else {
            dd_add(sum, term)
        };
    }
    sum
}

fn cos_series(r: Dd) -> Dd {
    let r2 = dd_mul(r, r);
    let mut term = dd(1.0);
    let mut sum = dd(1.0);
    for k in 1..=18 {
        term = dd_mul(term, r2);
        let divisor = ((2 * k - 1) * (2 * k)) as f64;
        term = dd_div_f(term, divisor);
        sum = if k % 2 == 1 {
            dd_sub(sum, term)
        } else {
            dd_add(sum, term)
        };
    }
    sum
}

fn reduce_quadrant(x: f64) -> (i64, Dd) {
    let q = dd_mul(dd(x), TWO_OVER_PI);
    let n = round_to_i64(q.hi + q.lo);
    let r = dd_sub(dd(x), dd_mul(PI_2, dd(n as f64)));
    (n, r)
}

/// Shared implementation for `sin` and `cos`; returns the reduced sine and
/// cosine pair plus the quadrant selector.
fn sin_cos_dd(x: f64) -> (Dd, Dd) {
    let (n, r) = reduce_quadrant(x);
    let s = sin_series(r);
    let c = cos_series(r);
    match n & 3 {
        0 => (s, c),
        1 => (c, dd_neg(s)),
        2 => (dd_neg(s), dd_neg(c)),
        _ => (dd_neg(c), s),
    }
}

/// Java `Math.sin(double)`.
pub fn sin(x: f64) -> f64 {
    if x.is_nan() || x.is_infinite() {
        return f64::NAN;
    }
    if x == 0.0 {
        return x;
    }
    dd_to_f64(sin_cos_dd(x).0)
}

/// Java `Math.cos(double)`.
pub fn cos(x: f64) -> f64 {
    if x.is_nan() || x.is_infinite() {
        return f64::NAN;
    }
    if x == 0.0 {
        return 1.0;
    }
    dd_to_f64(sin_cos_dd(x).1)
}

/// Java `Math.tan(double)`.
pub fn tan(x: f64) -> f64 {
    if x.is_nan() || x.is_infinite() {
        return f64::NAN;
    }
    if x == 0.0 {
        return x;
    }
    let (s, c) = sin_cos_dd(x);
    if c.hi == 0.0 && c.lo == 0.0 {
        return if s.hi.is_sign_negative() {
            f64::NEG_INFINITY
        } else {
            f64::INFINITY
        };
    }
    dd_to_f64(dd_div(s, c))
}

fn atan_pos_dd(x: Dd) -> Dd {
    // Halve the argument three times so |t| <= tan(pi/32), then use the
    // alternating Taylor series atan(t) = t - t^3/3 + t^5/5 - ...
    let mut t = x;
    for _ in 0..3 {
        let square = dd_mul(t, t);
        let root = dd_sqrt(dd_add(dd(1.0), square));
        t = dd_div(t, dd_add(dd(1.0), root));
    }
    let t2 = dd_mul(t, t);
    let mut power = t;
    let mut sum = t;
    for k in 1..=16 {
        power = dd_mul(power, t2);
        let term = dd_div_f(power, (2 * k + 1) as f64);
        sum = if k % 2 == 1 {
            dd_sub(sum, term)
        } else {
            dd_add(sum, term)
        };
    }
    dd_mul_f(sum, 8.0)
}

fn atan_any_dd(x: Dd) -> Dd {
    if x.hi > 1.0 {
        let inverse = dd_div(dd(1.0), x);
        dd_sub(PI_2, atan_pos_dd(inverse))
    } else {
        atan_pos_dd(x)
    }
}

/// Java `Math.atan(double)`.
pub fn atan(x: f64) -> f64 {
    if x.is_nan() {
        return f64::NAN;
    }
    if x == f64::INFINITY {
        return PI_2.hi;
    }
    if x == f64::NEG_INFINITY {
        return -PI_2.hi;
    }
    if x == 0.0 {
        return x;
    }
    let negative = x < 0.0;
    let magnitude = if negative { -x } else { x };
    let mut result = atan_any_dd(dd(magnitude));
    if negative {
        result = dd_neg(result);
    }
    dd_to_f64(result)
}

fn asin_small_dd(x: f64) -> Dd {
    // 0 <= x < 1. asin(x) = atan(x / sqrt(1 - x^2)).
    let x_dd = dd(x);
    let square = dd_mul(x_dd, x_dd);
    let root = dd_sqrt(dd_sub(dd(1.0), square));
    atan_any_dd(dd_div(x_dd, root))
}

/// Java `Math.asin(double)`.
pub fn asin(x: f64) -> f64 {
    if x.is_nan() || x.abs() > 1.0 {
        return f64::NAN;
    }
    if x == 0.0 {
        return x;
    }
    if x == 1.0 {
        return PI_2.hi;
    }
    if x == -1.0 {
        return -PI_2.hi;
    }
    let negative = x < 0.0;
    let magnitude = if negative { -x } else { x };
    let mut result = asin_small_dd(magnitude);
    if negative {
        result = dd_neg(result);
    }
    dd_to_f64(result)
}

/// Java `Math.acos(double)`.
pub fn acos(x: f64) -> f64 {
    if x.is_nan() || x.abs() > 1.0 {
        return f64::NAN;
    }
    if x == 1.0 {
        return 0.0;
    }
    if x == -1.0 {
        return PI.hi;
    }
    let result = if x >= 0.0 {
        dd_sub(PI_2, asin_small_dd(x))
    } else {
        let inner = asin_small_dd(-x);
        dd_add(PI_2, inner)
    };
    dd_to_f64(result)
}

/// Java `Math.atan2(double, double)`.
pub fn atan2(y: f64, x: f64) -> f64 {
    if y.is_nan() || x.is_nan() {
        return f64::NAN;
    }
    if y == 0.0 {
        if x.is_sign_negative() {
            return if y.is_sign_negative() { -PI.hi } else { PI.hi };
        }
        return y;
    }
    if x == 0.0 {
        return if y > 0.0 { PI_2.hi } else { -PI_2.hi };
    }
    if y.is_infinite() {
        if x.is_infinite() {
            let angle = if x < 0.0 {
                dd_mul_f(PI, 0.75)
            } else {
                PI_4
            };
            let value = dd_to_f64(angle);
            return if y < 0.0 { -value } else { value };
        }
        return if y > 0.0 { PI_2.hi } else { -PI_2.hi };
    }
    if x.is_infinite() {
        if x > 0.0 {
            return if y.is_sign_negative() { -0.0 } else { 0.0 };
        }
        return if y < 0.0 { -PI.hi } else { PI.hi };
    }
    let ratio = dd_div(dd(y.abs()), dd(x.abs()));
    let base = atan_any_dd(ratio);
    let result = if x > 0.0 {
        if y < 0.0 {
            dd_neg(base)
        } else {
            base
        }
    } else if y >= 0.0 {
        dd_sub(PI, base)
    } else {
        dd_sub(base, PI)
    };
    dd_to_f64(result)
}

fn exp_of(x: Dd) -> Dd {
    exp_dd(x)
}

/// Java `Math.expm1(double)`.
pub fn expm1(x: f64) -> f64 {
    if x.is_nan() {
        return f64::NAN;
    }
    if x == f64::INFINITY {
        return f64::INFINITY;
    }
    if x == f64::NEG_INFINITY {
        return -1.0;
    }
    if x > 709.782712893384 {
        return f64::INFINITY;
    }
    if x < -37.0 {
        return -1.0;
    }
    dd_to_f64(dd_sub(exp_of(dd(x)), dd(1.0)))
}

/// Java `Math.log1p(double)`.
pub fn log1p(x: f64) -> f64 {
    if x.is_nan() || x < -1.0 {
        return f64::NAN;
    }
    if x == -1.0 {
        return f64::NEG_INFINITY;
    }
    if x == f64::INFINITY {
        return f64::INFINITY;
    }
    if x == 0.0 {
        return x;
    }
    if x.abs() < 0.5 {
        // 2 * atanh(x / (2 + x)).
        let u = dd_div(dd(x), dd(2.0 + x));
        let u2 = dd_mul(u, u);
        let mut power = u;
        let mut sum = u;
        for k in 1..=24 {
            power = dd_mul(power, u2);
            let term = dd_div_f(power, (2 * k + 1) as f64);
            sum = dd_add(sum, term);
        }
        dd_to_f64(dd_mul_f(sum, 2.0))
    } else {
        log(1.0 + x)
    }
}

/// Java `Math.cbrt(double)`.
pub fn cbrt(x: f64) -> f64 {
    if x.is_nan() || x == 0.0 || x.is_infinite() {
        return x;
    }
    let negative = x < 0.0;
    let magnitude = if negative { -x } else { x };
    let logarithm = dd_mul(log_dd(magnitude), ONE_THIRD);
    let result = dd_to_f64(exp_dd(logarithm));
    if negative {
        -result
    } else {
        result
    }
}

/// Java `Math.hypot(double, double)`.
pub fn hypot(x: f64, y: f64) -> f64 {
    if x.is_infinite() || y.is_infinite() {
        return f64::INFINITY;
    }
    if x.is_nan() || y.is_nan() {
        return f64::NAN;
    }
    let ax = if x < 0.0 { -x } else { x };
    let ay = if y < 0.0 { -y } else { y };
    let (max, min) = if ax >= ay { (ax, ay) } else { (ay, ax) };
    if max == 0.0 {
        return 0.0;
    }
    let ratio = min / max;
    max * java_sqrt_f64(1.0 + ratio * ratio)
}

/// Java `Math.sinh(double)`.
pub fn sinh(x: f64) -> f64 {
    if x.is_nan() || x.is_infinite() || x == 0.0 {
        return x;
    }
    let negative = x < 0.0;
    let a = if negative { -x } else { x };
    if a > 710.0 {
        return if negative {
            f64::NEG_INFINITY
        } else {
            f64::INFINITY
        };
    }
    let result = if a < 0.25 {
        let a_dd = dd(a);
        let a2 = dd_mul(a_dd, a_dd);
        let mut term = a_dd;
        let mut sum = a_dd;
        for k in 1..=14 {
            term = dd_mul(term, a2);
            let divisor = ((2 * k) * (2 * k + 1)) as f64;
            term = dd_div_f(term, divisor);
            sum = dd_add(sum, term);
        }
        dd_to_f64(sum)
    } else {
        let positive = exp_dd(dd(a));
        if a > 360.0 {
            dd_to_f64(dd_scale_pow2(positive, -1))
        } else {
            let negative_exp = dd_div(dd(1.0), positive);
            dd_to_f64(dd_scale_pow2(dd_sub(positive, negative_exp), -1))
        }
    };
    if negative {
        -result
    } else {
        result
    }
}

/// Java `Math.cosh(double)`.
pub fn cosh(x: f64) -> f64 {
    if x.is_nan() {
        return f64::NAN;
    }
    if x.is_infinite() {
        return f64::INFINITY;
    }
    let a = if x < 0.0 { -x } else { x };
    if a > 710.0 {
        return f64::INFINITY;
    }
    if a < 0.25 {
        let a_dd = dd(a);
        let a2 = dd_mul(a_dd, a_dd);
        let mut term = dd(1.0);
        let mut sum = dd(1.0);
        for k in 1..=14 {
            term = dd_mul(term, a2);
            let divisor = ((2 * k - 1) * (2 * k)) as f64;
            term = dd_div_f(term, divisor);
            sum = dd_add(sum, term);
        }
        dd_to_f64(sum)
    } else {
        let positive = exp_dd(dd(a));
        if a > 360.0 {
            dd_to_f64(dd_scale_pow2(positive, -1))
        } else {
            let negative_exp = dd_div(dd(1.0), positive);
            dd_to_f64(dd_scale_pow2(dd_add(positive, negative_exp), -1))
        }
    }
}

/// Java `Math.tanh(double)`.
pub fn tanh(x: f64) -> f64 {
    if x.is_nan() || x == 0.0 {
        return x;
    }
    if x.is_infinite() {
        return if x > 0.0 { 1.0 } else { -1.0 };
    }
    let negative = x < 0.0;
    let a = if negative { -x } else { x };
    if a > 20.0 {
        return if negative { -1.0 } else { 1.0 };
    }
    let twice = exp_dd(dd(-2.0 * a));
    let one = dd(1.0);
    let result = dd_to_f64(dd_div(dd_sub(one, twice), dd_add(one, twice)));
    if negative {
        -result
    } else {
        result
    }
}

/// Java `Math.toRadians(double)`.
pub fn to_radians(x: f64) -> f64 {
    x * 0.017453292519943295
}

/// Java `Math.toDegrees(double)`.
pub fn to_degrees(x: f64) -> f64 {
    x * 57.29577951308232
}

/// Java `Math.ulp(double)`.
pub fn ulp_double(x: f64) -> f64 {
    let bits = x.to_bits();
    let exp = ((bits >> 52) & 0x7ff) as i32;
    let frac = bits & 0x000f_ffff_ffff_ffff;
    if exp == 0x7ff {
        if frac != 0 {
            return f64::NAN;
        }
        return if bits >> 63 == 0 {
            f64::INFINITY
        } else {
            f64::NEG_INFINITY
        };
    }
    if exp == 0 {
        return f64::from_bits(1);
    }
    let e = exp - 1023 - 52;
    if e >= -1022 {
        f64::from_bits(((e + 1023) as u64) << 52)
    } else {
        f64::from_bits(1)
    }
}

/// Java `Math.ulp(float)`.
pub fn ulp_float(x: f32) -> f32 {
    let bits = x.to_bits();
    let exp = ((bits >> 23) & 0xff) as i32;
    let frac = bits & 0x007f_ffff;
    if exp == 0xff {
        if frac != 0 {
            return f32::NAN;
        }
        return if bits >> 31 == 0 {
            f32::INFINITY
        } else {
            f32::NEG_INFINITY
        };
    }
    if exp == 0 {
        return f32::from_bits(1);
    }
    let e = exp - 127 - 23;
    if e >= -126 {
        f32::from_bits(((e + 127) as u32) << 23)
    } else {
        f32::from_bits(1)
    }
}

/// Java `Math.nextUp(double)`.
pub fn next_up_double(x: f64) -> f64 {
    let bits = x.to_bits();
    let mag = bits & 0x7fff_ffff_ffff_ffff;
    if mag > 0x7ff0_0000_0000_0000 {
        return x;
    }
    if mag == 0 {
        return f64::from_bits(1);
    }
    if bits >> 63 == 0 {
        if mag == 0x7ff0_0000_0000_0000 {
            return x;
        }
        f64::from_bits(bits + 1)
    } else {
        f64::from_bits(bits - 1)
    }
}

/// Java `Math.nextDown(double)`.
pub fn next_down_double(x: f64) -> f64 {
    let negated = f64::from_bits(x.to_bits() ^ 0x8000_0000_0000_0000);
    let up = next_up_double(negated);
    f64::from_bits(up.to_bits() ^ 0x8000_0000_0000_0000)
}

/// Java `Math.nextUp(float)`.
pub fn next_up_float(x: f32) -> f32 {
    let bits = x.to_bits();
    let mag = bits & 0x7fff_ffff;
    if mag > 0x7f80_0000 {
        return x;
    }
    if mag == 0 {
        return f32::from_bits(1);
    }
    if bits >> 31 == 0 {
        if mag == 0x7f80_0000 {
            return x;
        }
        f32::from_bits(bits + 1)
    } else {
        f32::from_bits(bits - 1)
    }
}

/// Java `Math.nextDown(float)`.
pub fn next_down_float(x: f32) -> f32 {
    let negated = f32::from_bits(x.to_bits() ^ 0x8000_0000);
    let up = next_up_float(negated);
    f32::from_bits(up.to_bits() ^ 0x8000_0000)
}

/// Java `Math.nextAfter(double,double)`.
pub fn next_after_double(x: f64, y: f64) -> f64 {
    if x.is_nan() || y.is_nan() {
        return f64::NAN;
    }
    if x == y {
        return y;
    }
    if x == 0.0 {
        return if y > 0.0 {
            f64::from_bits(1)
        } else if y < 0.0 {
            -f64::from_bits(1)
        } else {
            y
        };
    }
    if x < y {
        next_up_double(x)
    } else {
        next_down_double(x)
    }
}

/// Java `Math.nextAfter(float,double)` (direction is a double).
pub fn next_after_float(x: f32, y: f64) -> f32 {
    if x.is_nan() || y.is_nan() {
        return f32::NAN;
    }
    if x as f64 == y {
        return y as f32;
    }
    if x == 0.0 {
        return if y > 0.0 {
            f32::from_bits(1)
        } else if y < 0.0 {
            -f32::from_bits(1)
        } else {
            y as f32
        };
    }
    if (x as f64) < y {
        next_up_float(x)
    } else {
        next_down_float(x)
    }
}

/// Round a finite double to the nearest integer, ties to even, using integer
/// conversion only for the exactly representable range below 2^52.
fn rint_ties_even(q: f64) -> f64 {
    if !(q == q) || q.is_infinite() || q.abs() >= 4503599627370496.0 {
        return q;
    }
    let truncated = q as i64;
    let done = truncated as f64;
    let floor = if done > q { done - 1.0 } else { done };
    let diff = q - floor;
    if diff > 0.5 {
        floor + 1.0
    } else if diff < 0.5 {
        floor
    } else if ((floor as i64) & 1) == 0 {
        floor
    } else {
        floor + 1.0
    }
}

/// Java `Math.IEEEremainder(double,double)`.
pub fn ieee_remainder(x: f64, y: f64) -> f64 {
    if x.is_nan() || y.is_nan() {
        return f64::NAN;
    }
    if x.is_infinite() || y == 0.0 {
        return f64::NAN;
    }
    if y.is_infinite() {
        return x;
    }
    let ax = if x < 0.0 { -x } else { x };
    let ay = if y < 0.0 { -y } else { y };
    if x == 0.0 || ax < ay {
        return x;
    }
    let quotient = x / y;
    let n = rint_ties_even(quotient);
    let remainder = x - y * n;
    if remainder == 0.0 {
        if x.is_sign_negative() {
            -0.0
        } else {
            0.0
        }
    } else {
        remainder
    }
}
