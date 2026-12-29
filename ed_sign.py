"""Ed25519 RFC8032 reference implementation (signing side)."""
import hashlib
b = 256
q = 2**255 - 19
l = 2**252 + 27742317777372353535851937790883648493
def H(m): return hashlib.sha512(m).digest()
def expmod(b_, e, m):
    return pow(b_, e, m)
def inv(x): return pow(x, q-2, q)
d = -121665 * inv(121666) % q
I = pow(2, (q-1)//4, q)
def xrecover(y):
    xx = (y*y-1) * inv(d*y*y+1) % q
    x = pow(xx, (q+3)//8, q)
    if (x*x - xx) % q != 0: x = (x*I) % q
    if x % 2 != 0: x = q-x
    return x
By = 4 * inv(5) % q
Bx = xrecover(By)
B = [Bx % q, By]
def edwards(P, Q):
    x1, y1 = P; x2, y2 = Q
    denom = inv(1 + d*x1*x2*y1*y2)
    x3 = (x1*y2 + x2*y1) * denom % q
    denom2 = inv(1 - d*x1*x2*y1*y2)
    y3 = (y1*y2 + x1*x2) * denom2 % q
    return [x3, y3]
def scalarmult(P, e):
    if e == 0: return [0, 1]
    Q = scalarmult(P, e//2)
    Q = edwards(Q, Q)
    if e & 1: Q = edwards(Q, P)
    return Q
def encodeint(y):
    return y.to_bytes(b//8, 'little')
def encodepoint(P):
    x, y = P
    bits = [(y >> i) & 1 for i in range(b-1)] + [x & 1]
    return bytes(sum(bits[i*8+j] << j for j in range(8)) for i in range(b//8))
def bit(h, i):
    return (h[i//8] >> (i % 8)) & 1
def _publickey(sk):
    h = H(sk)
    a = 2**(b-2) + sum(2**i * bit(h, i) for i in range(3, b-2))
    A = scalarmult(B, a)
    return encodepoint(A)
def Hint(m):
    h = H(m)
    return sum(2**i * bit(h, i) for i in range(2*b))
def _signature(m, sk, pk):
    h = H(sk)
    a = 2**(b-2) + sum(2**i * bit(h, i) for i in range(3, b-2))
    r = Hint(h[b//8:b//4] + m)
    R = scalarmult(B, r)
    S = (r + Hint(encodepoint(R) + pk + m) * a) % l
    return encodepoint(R) + encodeint(S)
