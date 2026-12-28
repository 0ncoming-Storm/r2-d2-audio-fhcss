--  Hamming(7,4) forward error correction for 4-bit nibbles.
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Hamming with SPARK_Mode is
   --  Codeword positions 1..7 are stored in bits 6..0 of the result.
   function Encode (D : Nibble) return Byte;

   function Bit_At (Code : Byte; Pos : Natural) return Nibble
     with Pre => Pos < 8,
          Post => Bit_At'Result <= 1;

   procedure Decode (Code : Byte; D : out Nibble; Corrected : out Boolean)
     with Post => D <= 15;
end Fhcss_Hamming;
