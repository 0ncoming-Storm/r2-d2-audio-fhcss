with Interfaces; use Interfaces;
with Fhcss_Crc;
with Fhcss_Hamming;
with Fhcss_Lfsr;

package body Fhcss_Framing with SPARK_Mode is
   use type Interfaces.Unsigned_8;
   use type Interfaces.Unsigned_16;
   use Fhcss_Crc;
   use Fhcss_Hamming;
   use Fhcss_Lfsr;

   function Hi_Nibble (B : Byte) return Nibble is
   begin
      return Nibble (Shift_Right (B, 4) mod 16);
   end Hi_Nibble;

   function Lo_Nibble (B : Byte) return Nibble is
   begin
      return Nibble (B mod 16);
   end Lo_Nibble;

   function Payload_Symbols_For (Length : Payload_Length)
                                 return Payload_Symbol_Count is
   begin
      return (7 * (Length + 2) + 1) / 2;
   end Payload_Symbols_For;

   function Gray (D : Nibble) return Nibble is
   begin
      case D is
         when 0  => return 0;
         when 1  => return 1;
         when 2  => return 3;
         when 3  => return 2;
         when 4  => return 6;
         when 5  => return 7;
         when 6  => return 5;
         when 7  => return 4;
         when 8  => return 12;
         when 9  => return 13;
         when 10 => return 15;
         when 11 => return 14;
         when 12 => return 10;
         when 13 => return 11;
         when 14 => return 9;
         when 15 => return 8;
      end case;
   end Gray;

   function Gray_Inverse (G : Nibble) return Nibble is
   begin
      case G is
         when 0  => return 0;
         when 1  => return 1;
         when 2  => return 3;
         when 3  => return 2;
         when 4  => return 7;
         when 5  => return 6;
         when 6  => return 4;
         when 7  => return 5;
         when 8  => return 15;
         when 9  => return 14;
         when 10 => return 12;
         when 11 => return 13;
         when 12 => return 8;
         when 13 => return 9;
         when 14 => return 11;
         when 15 => return 10;
      end case;
   end Gray_Inverse;

   procedure Build_Frame (Payload : Byte_Array;
                          Seed    : Word16;
                          Frame   : out Frame_Plan;
                          Count   : out Frame_Count) is
      H        : Hopper := Reset (Seed);
      Len      : constant Payload_Length := Payload_Length (Payload'Length);
      Len_Byte : constant Byte := Byte (Len);
      Crc8_Val : constant Byte := CRC8_Byte (0, Len_Byte);
      Crc      : constant Word16 := CRC16 (Payload);
      Buf      : Byte_Array (0 .. Max_Payload + 1) := (others => 0);
      Bits     : Nibble_Array (0 .. 1819) := (others => 0);
      N_Bits   : constant Natural := 14 * (Len + 2);
      N_Syms   : constant Payload_Symbol_Count := Payload_Symbols_For (Len);
      Hdr      : constant Nibble_Array (0 .. 3) :=
        (Hi_Nibble (Len_Byte), Lo_Nibble (Len_Byte),
         Hi_Nibble (Crc8_Val), Lo_Nibble (Crc8_Val));
      Ch       : Channel_Index;
   begin
      Frame := (others => (Channel => 0, Value => 0, Down => False));

      for K in 0 .. Preamble_Symbols - 1 loop
         Frame (K) := (Channel => 0, Value => 0, Down => False);
      end loop;
      for K in 0 .. Sfd_Symbols - 1 loop
         Frame (Preamble_Symbols + K) :=
           (Channel => 0, Value => 0, Down => True);
      end loop;

      for K in 0 .. Header_Symbols - 1 loop
         Next (H, Ch);
         Frame (Sync_Symbols + K) :=
           (Channel => Ch, Value => Gray (Hdr (K)), Down => False);
      end loop;

      for I in 0 .. Len - 1 loop
         Buf (I) := Payload (I);
      end loop;
      Buf (Len) := Byte (Shift_Right (Crc, 8) mod 256);
      Buf (Len + 1) := Byte (Crc mod 256);

      for J in 0 .. Len + 1 loop
         declare
            Code_Hi : constant Byte := Encode (Hi_Nibble (Buf (J)));
            Code_Lo : constant Byte := Encode (Lo_Nibble (Buf (J)));
         begin
            for K in 0 .. 6 loop
               Bits (14 * J + K) := Bit_At (Code_Hi, 6 - K);
               Bits (14 * J + 7 + K) := Bit_At (Code_Lo, 6 - K);
            end loop;
         end;
      end loop;

      for Sym in 0 .. N_Syms - 1 loop
         declare
            B0 : constant Nibble :=
              (if 4 * Sym + 0 < N_Bits and then Bits (4 * Sym + 0) = 1
               then 1 else 0);
            B1 : constant Nibble :=
              (if 4 * Sym + 1 < N_Bits and then Bits (4 * Sym + 1) = 1
               then 1 else 0);
            B2 : constant Nibble :=
              (if 4 * Sym + 2 < N_Bits and then Bits (4 * Sym + 2) = 1
               then 1 else 0);
            B3 : constant Nibble :=
              (if 4 * Sym + 3 < N_Bits and then Bits (4 * Sym + 3) = 1
               then 1 else 0);
            V  : constant Nibble := B0 * 8 + B1 * 4 + B2 * 2 + B3;
         begin
            Next (H, Ch);
            Frame (Sync_Symbols + Header_Symbols + Sym) :=
              (Channel => Ch, Value => Gray (V), Down => False);
         end;
      end loop;

      Count := Frame_Count (Sync_Symbols + Header_Symbols + N_Syms);
   end Build_Frame;

   procedure Decode_Header (Nibs   : Nibble_Array;
                            Length : out Payload_Length;
                            Valid  : out Boolean) is
      L   : constant Natural := Nibs (0) * 16 + Nibs (1);
      C   : constant Natural := Nibs (2) * 16 + Nibs (3);
      Exp : Byte;
   begin
      Length := 0;
      Valid := False;
      if L <= Max_Payload then
         Exp := CRC8_Byte (0, Byte (L));
         if C = Natural (Exp) then
            Length := L;
            Valid := True;
         end if;
      end if;
   end Decode_Header;

   procedure Decode_Payload (Symbols   : Nibble_Array;
                             Length    : Payload_Length;
                             Payload   : out Byte_Array;
                             Payload_Len : out Natural;
                             Corrected : out Natural;
                             Valid     : out Boolean) is
      Buf     : Byte_Array (0 .. Max_Payload + 1) := (others => 0);
      Code    : Byte;
      Nib_Hi  : Nibble;
      Nib_Lo  : Nibble;
      Corr    : Boolean;
      Total_Corr : Natural := 0;
      Calc_Crc : Word16;
      Exp_Crc  : Word16;
   begin
      Payload := (others => 0);
      for J in 0 .. Length + 1 loop
         pragma Loop_Invariant (Total_Corr <= 2 * J);
         Code := 0;
         for K in 0 .. 6 loop
            declare
               Bit_Index : constant Natural := 14 * J + K;
               Sym_Idx   : constant Natural := Bit_Index / 4;
               Bit_Val   : constant Nibble :=
                 Bit_At (Byte (Symbols (Sym_Idx)), 3 - Bit_Index mod 4);
            begin
               Code := Code * 2 + Byte (Bit_Val);
            end;
         end loop;
         Decode (Code, Nib_Hi, Corr);
         if Corr then
            Total_Corr := Total_Corr + 1;
         end if;

         Code := 0;
         for K in 0 .. 6 loop
            declare
               Bit_Index : constant Natural := 14 * J + 7 + K;
               Sym_Idx   : constant Natural := Bit_Index / 4;
               Bit_Val   : constant Nibble :=
                 Bit_At (Byte (Symbols (Sym_Idx)), 3 - Bit_Index mod 4);
            begin
               Code := Code * 2 + Byte (Bit_Val);
            end;
         end loop;
         Decode (Code, Nib_Lo, Corr);
         if Corr then
            Total_Corr := Total_Corr + 1;
         end if;

         Buf (J) := Byte (Nib_Hi * 16 + Nib_Lo);
      end loop;

      if Length = 0 then
         Calc_Crc := 16#FFFF#;
      else
         Calc_Crc := CRC16 (Buf (0 .. Length - 1));
      end if;
      Exp_Crc := Word16 (Buf (Length)) * 256 + Word16 (Buf (Length + 1));

      pragma Assert (Total_Corr <= 2 * (Length + 2));
      Payload_Len := Length;
      Corrected := Total_Corr;
      Valid := Calc_Crc = Exp_Crc;
      for I in 0 .. Length - 1 loop
         Payload (I) := Buf (I);
      end loop;
   end Decode_Payload;
end Fhcss_Framing;
