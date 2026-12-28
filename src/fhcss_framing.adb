with Interfaces; use Interfaces;
with Fhcss_Crc;
with Fhcss_RS;
with Fhcss_Lfsr;

package body Fhcss_Framing with SPARK_Mode is
   use type Interfaces.Unsigned_8;
   use type Interfaces.Unsigned_16;
   use Fhcss_Crc;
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
      return 2 * (Length + 2 + RS_Parity);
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
      Data     : Byte_Array (0 .. Max_Data_Bytes - 1) := (others => 0);
      Code_Buf : Byte_Array (0 .. Max_Codeword - 1) := (others => 0);
      Parity   : Byte_Array (0 .. RS_Parity - 1) := (others => 0);
      N_Bytes  : constant Natural := Len + 2 + RS_Parity;
      N_Syms   : constant Payload_Symbol_Count := Payload_Symbols_For (Len);
      Hdr      : constant Nibble_Array (0 .. Header_Symbols - 1) :=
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

      --  Header symbols repeat on channel 0 for robustness.
      for R in 0 .. Header_Repetitions - 1 loop
         for K in 0 .. Header_Symbols - 1 loop
            Frame (Sync_Symbols + R * Header_Symbols + K) :=
              (Channel => 0, Value => Gray (Hdr (K)), Down => False);
         end loop;
      end loop;

      for I in 0 .. Len - 1 loop
         Data (I) := Payload (I);
      end loop;
      Data (Len) := Byte (Shift_Right (Crc, 8) mod 256);
      Data (Len + 1) := Byte (Crc mod 256);

      Fhcss_RS.Encode (Data (0 .. Len + 1), Parity);

      for J in 0 .. Len + 1 loop
         Code_Buf (J) := Data (J);
      end loop;
      for J in 0 .. RS_Parity - 1 loop
         Code_Buf (Len + 2 + J) := Parity (J);
      end loop;

      pragma Assert (N_Syms = 2 * N_Bytes);
      for Sym in 0 .. N_Syms - 1 loop
         declare
            Byte_Idx : constant Natural := Sym / 2;
            V        : constant Nibble :=
              (if Sym mod 2 = 0 then Hi_Nibble (Code_Buf (Byte_Idx))
               else Lo_Nibble (Code_Buf (Byte_Idx)));
         begin
            Next (H, Ch);
            Frame (Sync_Symbols + Header_Wire_Symbols + Sym) :=
              (Channel => Ch, Value => Gray (V), Down => False);
         end;
      end loop;

      Count := Frame_Count (Sync_Symbols + Header_Wire_Symbols + N_Syms);
   end Build_Frame;

   procedure Decode_Header (Nibs   : Nibble_Array;
                            Length : out Payload_Length;
                            Valid  : out Boolean) is
      Vote        : Nibble_Array (0 .. Header_Symbols - 1) := (others => 0);
      A, B, C     : Nibble;
      Majority_Ok : Boolean := True;
      L           : Natural := 0;
      Crc_Val     : Natural := 0;
      Exp         : Byte;
   begin
      Length := 0;
      Valid := False;
      for K in 0 .. Header_Symbols - 1 loop
         A := Nibs (K);
         B := Nibs (K + Header_Symbols);
         C := Nibs (K + 2 * Header_Symbols);
         if A = B or else A = C then
            Vote (K) := A;
         elsif B = C then
            Vote (K) := B;
         else
            Majority_Ok := False;
         end if;
      end loop;
      if not Majority_Ok then
         return;
      end if;
      L := Natural (Vote (0)) * 16 + Natural (Vote (1));
      Crc_Val := Natural (Vote (2)) * 16 + Natural (Vote (3));
      if L <= Max_Payload then
         pragma Assert (L <= Max_Payload);
         Exp := CRC8_Byte (0, Byte (L));
         if Crc_Val = Natural (Exp) then
            Length := Payload_Length (L);
            Valid := True;
         end if;
      end if;
   end Decode_Header;

   procedure Decode_Payload (Symbols   : Nibble_Array;
                             Erasures  : Boolean_Array;
                             Length    : Payload_Length;
                             Payload   : out Byte_Array;
                             Payload_Len : out Natural;
                             Corrected : out Natural;
                             Valid     : out Boolean) is
      N_Bytes   : constant Natural := Length + 2 + RS_Parity;
      Code_Buf  : Byte_Array (0 .. Max_Codeword - 1) := (others => 0);
      Erased    : Boolean_Array (0 .. Max_Codeword - 1) :=
        (others => False);
      Rs_Corr   : Natural;
      Rs_Valid  : Boolean;
      Calc_Crc  : Word16;
      Exp_Crc   : Word16;
   begin
      Payload := (others => 0);
      pragma Assert (Symbols'Length >= 2 * N_Bytes);
      pragma Assert (Erasures'Length >= 2 * N_Bytes);
      for J in 0 .. N_Bytes - 1 loop
         declare
            Hi : constant Nibble := Symbols (2 * J);
            Lo : constant Nibble := Symbols (2 * J + 1);
         begin
            Code_Buf (J) := Byte (Hi * 16 + Lo);
            Erased (J) := Erasures (2 * J) or else Erasures (2 * J + 1);
         end;
      end loop;

      Fhcss_RS.Decode (Code_Buf, Length + 2, Erased, Rs_Corr, Rs_Valid);

      if Length = 0 then
         Calc_Crc := 16#FFFF#;
      else
         Calc_Crc := CRC16 (Code_Buf (0 .. Length - 1));
      end if;
      Exp_Crc := Word16 (Code_Buf (Length)) * 256
        + Word16 (Code_Buf (Length + 1));

      Payload_Len := Length;
      Corrected := Rs_Corr;
      Valid := Rs_Valid and then Calc_Crc = Exp_Crc;
      for I in 0 .. Length - 1 loop
         Payload (I) := Code_Buf (I);
      end loop;
   end Decode_Payload;
end Fhcss_Framing;
