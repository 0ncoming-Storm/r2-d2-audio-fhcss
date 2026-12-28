with Interfaces; use Interfaces;

package body Fhcss_Hamming with SPARK_Mode is
   function Bit_At (Code : Byte; Pos : Natural) return Nibble is
   begin
      return Nibble (Shift_Right (Code, Pos) mod 2);
   end Bit_At;

   function Encode (D : Nibble) return Byte is
      D0 : constant Nibble := (D / 8) mod 2;
      D1 : constant Nibble := (D / 4) mod 2;
      D2 : constant Nibble := (D / 2) mod 2;
      D3 : constant Nibble := D mod 2;
      P1 : constant Nibble := (D0 + D1 + D3) mod 2;
      P2 : constant Nibble := (D0 + D2 + D3) mod 2;
      P4 : constant Nibble := (D1 + D2 + D3) mod 2;
   begin
      return Byte (P1) * 64 + Byte (P2) * 32 + Byte (D0) * 16
        + Byte (P4) * 8 + Byte (D1) * 4 + Byte (D2) * 2 + Byte (D3);
   end Encode;

   procedure Decode (Code : Byte; D : out Nibble; Corrected : out Boolean) is
      C   : Byte := Code and 16#7F#;
      D0  : Nibble;
      D1  : Nibble;
      D2  : Nibble;
      D3  : Nibble;
      S1  : Nibble;
      S2  : Nibble;
      S4  : Nibble;
      Pos : Natural range 0 .. 7;
   begin
      D0 := Bit_At (C, 4);
      D1 := Bit_At (C, 2);
      D2 := Bit_At (C, 1);
      D3 := Bit_At (C, 0);
      S1 := (Bit_At (C, 6) + D0 + D1 + D3) mod 2;
      S2 := (Bit_At (C, 5) + D0 + D2 + D3) mod 2;
      S4 := (Bit_At (C, 3) + D1 + D2 + D3) mod 2;
      Pos := S1 + 2 * S2 + 4 * S4;
      Corrected := Pos /= 0;
      if Pos /= 0 then
         C := C xor Shift_Left (Byte (1), 7 - Pos);
         D0 := Bit_At (C, 4);
         D1 := Bit_At (C, 2);
         D2 := Bit_At (C, 1);
         D3 := Bit_At (C, 0);
      end if;
      D := D0 * 8 + D1 * 4 + D2 * 2 + D3;
   end Decode;
end Fhcss_Hamming;
