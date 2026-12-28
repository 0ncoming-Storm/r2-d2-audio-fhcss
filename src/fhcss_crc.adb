with Interfaces; use Interfaces;

package body Fhcss_Crc with SPARK_Mode is
   function CRC8_Byte (C : Byte; B : Byte) return Byte is
      R : Byte := C xor B;
   begin
      for I in 1 .. 8 loop
         if (R and 16#80#) /= 0 then
            R := Shift_Left (R, 1) xor 16#07#;
         else
            R := Shift_Left (R, 1);
         end if;
      end loop;
      return R;
   end CRC8_Byte;

   function CRC8 (Data : Byte_Array) return Byte is
      R : Byte := 0;
   begin
      for I in Data'Range loop
         R := CRC8_Byte (R, Data (I));
      end loop;
      return R;
   end CRC8;

   function CRC16_Byte (C : Word16; B : Byte) return Word16 is
      R : Word16 := C xor Shift_Left (Word16 (B), 8);
   begin
      for I in 1 .. 8 loop
         if (R and 16#8000#) /= 0 then
            R := Shift_Left (R, 1) xor 16#1021#;
         else
            R := Shift_Left (R, 1);
         end if;
      end loop;
      return R;
   end CRC16_Byte;

   function CRC16 (Data : Byte_Array) return Word16 is
      R : Word16 := 16#FFFF#;
   begin
      for I in Data'Range loop
         R := CRC16_Byte (R, Data (I));
      end loop;
      return R;
   end CRC16;
end Fhcss_Crc;
