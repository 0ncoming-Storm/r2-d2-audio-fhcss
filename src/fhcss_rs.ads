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

   --  Correct up to RS_Max_Errors byte errors in Codeword (0 .. N-1),
   --  where N = Data_Len + RS_Parity.  Codeword is modified in place.
   procedure Decode (Codeword  : in out Byte_Array;
                     Data_Len  : Natural;
                     Corrected : out Natural;
                     Valid     : out Boolean)
     with Pre => Codeword'First = 0
                 and then Codeword'Last <= Max_Codeword - 1
                 and then Data_Len >= 2
                 and then Data_Len <= Max_Data_Bytes
                 and then Codeword'Last >= Data_Len + RS_Parity - 1,
          Post => Corrected <= RS_Max_Errors;
end Fhcss_RS;
