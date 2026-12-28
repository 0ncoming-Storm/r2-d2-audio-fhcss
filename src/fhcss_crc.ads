--  CRC-8 (poly 0x07, init 0x00) and CRC-16 (poly 0x1021, init 0xFFFF).
with Interfaces; use Interfaces;
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Crc with SPARK_Mode is
   function CRC8_Byte (C : Byte; B : Byte) return Byte;
   function CRC8 (Data : Byte_Array) return Byte
     with Pre => Data'First = 0;
   function CRC16_Byte (C : Word16; B : Byte) return Word16;
   function CRC16 (Data : Byte_Array) return Word16
     with Pre => Data'First = 0;
end Fhcss_Crc;
