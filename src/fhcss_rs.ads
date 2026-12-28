--  Shortened Reed-Solomon FEC over GF(256), parity RS_Parity bytes.
with Fhcss_Types; use Fhcss_Types;

package Fhcss_RS with SPARK_Mode is
   --  Compute RS_Parity parity bytes for Data (systematic encoding).
   procedure Encode (Data   : Byte_Array;
                     Parity : out Byte_Array)
     with Pre => Data'First = 0
                 and then Data'Length >= 2
                 and then Data'Length <= Max_Data_Bytes
                 and then Parity'First = 0
                 and then Parity'Length = RS_Parity;

   --  Correct errors and erasures in Codeword (0 .. N-1), where
   --  N = Data_Len + RS_Parity.  Erasures(Pos) = True marks a known bad
   --  byte position.  Valid combinations satisfy 2 * errors + erasures <=
   --  RS_Parity.  Codeword is modified in place.
   procedure Decode (Codeword  : in out Byte_Array;
                     Data_Len  : Natural;
                     Erasures  : Boolean_Array;
                     Corrected : out Natural;
                     Valid     : out Boolean)
     with Pre => Codeword'First = 0
                 and then Codeword'Last <= Max_Codeword - 1
                 and then Data_Len >= 2
                 and then Data_Len <= Max_Data_Bytes
                 and then Codeword'Last >= Data_Len + RS_Parity - 1
                 and then Erasures'First = 0
                 and then Erasures'Last >= Data_Len + RS_Parity - 1,
          Post => Corrected <= RS_Parity;
end Fhcss_RS;
