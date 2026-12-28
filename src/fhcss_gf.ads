--  GF(256) arithmetic for the shortened Reed-Solomon code.
--  Primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D), alpha = 2.
with Interfaces;
with Fhcss_Types; use Fhcss_Types;
use type Interfaces.Unsigned_8;

package Fhcss_GF with SPARK_Mode is
   function Mul (A, B : Byte) return Byte
     with Global => null,
          Post => (if A = 0 or else B = 0 then Mul'Result = 0);

   function Inv (A : Byte) return Byte
     with Global => null,
          Post => (if A = 0 then Inv'Result = 0);

   function Alpha (E : Integer) return Byte
     with Global => null,
          Post => (if E mod 255 = 0 then Alpha'Result = 1);
end Fhcss_GF;
