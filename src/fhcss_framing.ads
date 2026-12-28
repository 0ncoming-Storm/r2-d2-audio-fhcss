--  Packet framing: preamble, SFD, header, Reed-Solomon-coded payload.
with Fhcss_Types; use Fhcss_Types;

package Fhcss_Framing with SPARK_Mode is
   function Payload_Symbols_For (Length : Payload_Length)
                                 return Payload_Symbol_Count
     with Post => Payload_Symbols_For'Result =
       2 * (Length + 2 + RS_Parity);

   function Gray (D : Nibble) return Nibble;
   function Gray_Inverse (G : Nibble) return Nibble;

   procedure Build_Frame (Payload : Byte_Array;
                          Seed    : Word16;
                          Frame   : out Frame_Plan;
                          Count   : out Frame_Count)
     with Pre => Payload'First = 0 and Payload'Length <= Max_Payload;

   procedure Decode_Header (Nibs   : Nibble_Array;
                            Length : out Payload_Length;
                            Valid  : out Boolean)
     with Pre => Nibs'First = 0 and Nibs'Length >= Header_Wire_Symbols;

   procedure Decode_Payload (Symbols   : Nibble_Array;
                             Erasures  : Boolean_Array;
                             Length    : Payload_Length;
                             Payload   : out Byte_Array;
                             Payload_Len : out Natural;
                             Corrected : out Natural;
                             Valid     : out Boolean)
     with Pre => Symbols'First = 0
                 and then Symbols'Last <= Max_Payload_Symbols
                 and then Symbols'Length >= 2 * (Length + 2 + RS_Parity)
                 and then Erasures'First = 0
                 and then Erasures'Last <= Max_Payload_Symbols
                 and then Erasures'Length >= 2 * (Length + 2 + RS_Parity)
                 and then Payload'First = 0
                 and then Payload'Last <= Max_Payload - 1
                 and then Payload'Length >= Length,
          Post => Payload_Len = Length
                  and then Corrected <= RS_Parity;
end Fhcss_Framing;
