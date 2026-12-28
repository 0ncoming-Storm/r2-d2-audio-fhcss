--  Deterministic 16-bit Galois LFSR for frequency hopping.
with Interfaces; use Interfaces;
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Lfsr with SPARK_Mode is
   type Hopper is record
      State : Word16 := 1;
      Prev  : Channel_Index := 0;
   end record;

   function Step (S : Word16) return Word16;

   function Reset (Seed : Word16) return Hopper;

   procedure Next (H : in out Hopper; C : out Channel_Index)
     with Post => C /= H'Old.Prev;
end Fhcss_Lfsr;
